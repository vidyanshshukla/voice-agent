import os
import re
import time
from urllib.parse import urlencode
from xml.sax.saxutils import escape
from dotenv import load_dotenv

load_dotenv(override=True)

from fastapi import BackgroundTasks, FastAPI, Form, Response
from graph.agents import detail_agent_node
from graph.nodes import log_call_node
from graph.workflow import build_workflow

app_api = FastAPI()
workflow = build_workflow()

BASE_URL = (
    os.getenv("PUBLIC_BASE_URL")
    or os.getenv("BASE_URL")
    or "https://dispatch-juggling-prewashed.ngrok-free.dev"
).rstrip("/")

MAX_DTMF_RETRIES = 2

# In-memory fallback keyed by CallSid in case query params are stripped across turns
_DTMF_RETRIES_BY_CALL: dict[str, int] = {}

_DNC_PATTERN = re.compile(
    r"\b(do\s*not\s*call|don'?t\s*call|stop\s*calling|remove\s*me|unsubscribe|opt\s*out|never\s*call)\b",
    re.IGNORECASE,
)
_CONFIRM_PATTERN = re.compile(
    r"\b(yes|yeah|yep|confirm|confirmed|okay|ok|sure|fine|haan|ha|theek|thik)\b",
    re.IGNORECASE,
)
_GATHER_HINTS = (
    "confirm, cancel, reschedule, do not call, stop calling, "
    "don't call me again, remove me, opt out, yes, no"
)

_DANGER_PATTERN = re.compile(
    r"\b(burn\w*|smoke|smoking|spark\w*|fire|jal\s*raha|jalne|dhuan|dhua|aag)\b",
    re.IGNORECASE,
)

_NOT_HOME_PATTERN = re.compile(
    r"\b((not|won['’]?t)\s+((be|been|being|bin|going|gonna|to|at|in|the|my)\s+)*(home|house|available)"
    r"|(nobody|no\s*one)\s+((will|be|been|at|in)\s+)*(home|there)"
    r"|ghar\s*(pe|par)?\s*(nahi|nahin))\b",
    re.IGNORECASE,
)


def _log_safely(state: dict) -> None:
    try:
        log_call_node(state)
    except Exception as exc:
        print(f"[WARN] safety log failed, FOLLOW UP MANUALLY: {state} error={exc}")


def _safety_response(background_tasks: BackgroundTasks, state: dict) -> Response:
    state.update({
        "outcome": "safety_escalation",
        "schedule_status": "needs_human_followup",
        "requires_human_followup": True,
    })
    background_tasks.add_task(_log_safely, state)  # runs after the reply is sent
    msg = (
        "Please switch off and unplug the appliance immediately, only if it is safe. "
        "If you see fire or smoke, leave the area and call emergency services. "
        "Our safety team will be alerted."
    )
    twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Say voice="Polly.Aditi">{escape(msg)}</Say>
  <Hangup/>
</Response>"""
    return Response(content=twiml, media_type="application/xml")


STEPS_BY_OUTCOME = {
    "confirmed": [
        (
            "problem",
            "Thank you for confirming your visit. Could you describe the problem with your appliance?",
        ),
        (
            "landmark",
            "Could you provide a landmark for your address?",
        ),
        (
            "slot",
            "Your appointment is scheduled for tomorrow. What is your preferred time slot?",
        ),
    ],
    "reschedule_requested": [
        (
            "date",
            "What is your preferred new date?",
        ),
        (
            "slot",
            "What time slot do you prefer?",
        ),
        (
            "problem",
            "What is the appliance problem?",
        ),
        (
            "landmark",
            "Can you provide a nearby landmark?",
        ),
    ],
}


def _build_gather_twiml(
    action_url: str,
    prompt_text: str,
    fallback_text: str = "We didn't catch that. Our team will follow up shortly.",
    num_digits: int = 1,
    timeout: int = 6,
) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Gather input="dtmf speech" numDigits="{num_digits}" timeout="{timeout}" language="en-IN"
          speechModel="phone_call" hints="{escape(_GATHER_HINTS)}"
          action="{escape(action_url)}"
          method="POST">
    <Say voice="Polly.Aditi">{escape(prompt_text)}</Say>
  </Gather>
  <Say voice="Polly.Aditi">{escape(fallback_text)}</Say>
  <Hangup/>
</Response>"""


@app_api.post("/voice/inbound")
def inbound_call(
    CallSid: str = Form(...),
    visit_id: int = 1,
    customer_id: int = 1,
    attempt_no: int = 1,
    dtmf_retries: int = 0,
):
    _DTMF_RETRIES_BY_CALL[CallSid] = dtmf_retries
    qs = urlencode({
        "visit_id": visit_id,
        "customer_id": customer_id,
        "attempt_no": attempt_no,
        "dtmf_retries": dtmf_retries,
    })
    outcome_url = f"{BASE_URL}/voice/outcome?{qs}"

    twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Gather input="dtmf speech" numDigits="1" timeout="8" speechTimeout="auto" language="en-IN"
          speechModel="phone_call" hints="{escape(_GATHER_HINTS)}"
          action="{escape(outcome_url)}"
          method="POST">
    <Say voice="Polly.Aditi">
      Press 1 to confirm tomorrow's repair visit, 2 to cancel, 3 to reschedule,
      or speak your problem, landmark, and preferred time in Hindi or English.
    </Say>
  </Gather>
  <Redirect method="POST">{escape(outcome_url)}</Redirect>
</Response>"""
    return Response(content=twiml, media_type="application/xml")


@app_api.post("/voice/outcome")
def handle_outcome(
    background_tasks: BackgroundTasks,
    CallSid: str = Form(...),
    Digits: str | None = Form(default=None),
    SpeechResult: str | None = Form(default=None),
    visit_id: int = 1,
    customer_id: int = 1,
    attempt_no: int = 1,
    dtmf_retries: int = 0,
):
    t0 = time.perf_counter()
    current_retries = max(dtmf_retries, _DTMF_RETRIES_BY_CALL.get(CallSid, 0))
    clean_digits = (Digits or "").strip() or None
    clean_speech = (SpeechResult or "").strip()

    # Fast-path: safety first, reply before any LLM call
    if _DANGER_PATTERN.search(clean_speech):
        _DTMF_RETRIES_BY_CALL.pop(CallSid, None)
        return _safety_response(background_tasks, {
            "call_id": CallSid,
            "visit_id": visit_id,
            "customer_id": customer_id,
            "attempt_no": attempt_no,
            "transcript": clean_speech,
        })

    # Fast-path: catch Do Not Call immediately without LLM latency
    if clean_speech and _DNC_PATTERN.search(clean_speech):
        _DTMF_RETRIES_BY_CALL.pop(CallSid, None)
        dnc_state = {
            "call_id": CallSid,
            "visit_id": visit_id,
            "customer_id": customer_id,
            "attempt_no": attempt_no,
            "do_not_call": True,
            "dtmf_key": clean_digits,
            "transcript": clean_speech,
            "outcome": "do_not_call_opt_out",
            "requires_human_followup": False,
        }
        try:
            log_call_node(dnc_state)
        except Exception as log_exc:
            print(f"[WARN] log_call_node on DNC fast-path failed: {log_exc}")
        print(
            f"[DEBUG] CallSid={CallSid} DNC fast-path SpeechResult={clean_speech!r} "
            f"total_ms={(time.perf_counter()-t0)*1000:.1f}"
        )
        msg = "Understood. You have been added to our Do Not Call list."
        twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Say voice="Polly.Aditi">{escape(msg)}</Say>
  <Hangup/>
</Response>"""
        return Response(content=twiml, media_type="application/xml")

    try:
        result = workflow.invoke({
            "call_id": CallSid,
            "visit_id": visit_id,
            "customer_id": customer_id,
            "do_not_call": False,
            "attempt_no": attempt_no,
            "dtmf_key": clean_digits,
            "transcript": clean_speech,
            "dtmf_retries": current_retries,
        })
        outcome = result.get("outcome", "needs_human_followup")
        details_complete = bool(result.get("details_complete", False))
        next_retries = int(result.get("dtmf_retries", current_retries))

        # Keep retry count consistent even if workflow doesn't return dtmf_retries
        if outcome == "invalid_key_reprompt" and next_retries == current_retries:
            next_retries = current_retries + 1

        _DTMF_RETRIES_BY_CALL[CallSid] = next_retries

        print(
            f"[DEBUG] CallSid={CallSid} Digits={clean_digits!r} "
            f"SpeechResult={SpeechResult!r} retries={current_retries}->{next_retries} "
            f"-> outcome={outcome!r}, complete={details_complete} "
            f"total_ms={(time.perf_counter()-t0)*1000:.1f}"
        )

        # Guard against speech misrecognition (e.g. 'health') falsely mapping to 'confirmed'
        if (
            outcome == "confirmed"
            and clean_digits is None
            and clean_speech
            and not _CONFIRM_PATTERN.search(clean_speech)
        ):
            qs = urlencode({
                "visit_id": visit_id,
                "customer_id": customer_id,
                "attempt_no": attempt_no,
                "dtmf_retries": next_retries,
            })
            retry_url = f"{BASE_URL}/voice/outcome?{qs}"
            twiml = _build_gather_twiml(
                action_url=retry_url,
                prompt_text=(
                    "Sorry, I didn't catch that clearly. Please press 1 to confirm, "
                    "2 to cancel, 3 to reschedule, or say do not call."
                ),
                fallback_text="We didn't receive a clear response. Our team will follow up shortly.",
                num_digits=1,
                timeout=6,
            )
            return Response(content=twiml, media_type="application/xml")

        # Case 1: Reprompt on invalid DTMF up to MAX_DTMF_RETRIES, then escalate
        if outcome == "invalid_key_reprompt":
            if next_retries <= MAX_DTMF_RETRIES:
                prompt_msg = result.get("prompt_message") or (
                    f"Wrong key '{clean_digits}'. Please press 1 to confirm, "
                    f"2 to cancel, or 3 to reschedule."
                )
                qs = urlencode({
                    "visit_id": visit_id,
                    "customer_id": customer_id,
                    "attempt_no": attempt_no,
                    "dtmf_retries": next_retries,
                })
                retry_url = f"{BASE_URL}/voice/outcome?{qs}"
                twiml = _build_gather_twiml(
                    action_url=retry_url,
                    prompt_text=prompt_msg,
                    fallback_text="We didn't receive a valid key. Routing to human follow-up.",
                    num_digits=1,
                    timeout=6,
                )
                return Response(content=twiml, media_type="application/xml")

            outcome = "needs_human_followup"
            result["requires_human_followup"] = True
            result["prompt_message"] = "Too many invalid keys. Routing to human follow-up."
            try:
                log_call_node({**result, "call_id": CallSid, "outcome": outcome})
            except Exception as log_exc:
                print(f"[WARN] log_call_node on escalation failed: {log_exc}")

        # Chain step-by-step into Task 2 (Detail Agent) for confirm / reschedule
        if outcome in STEPS_BY_OUTCOME and not details_complete:
            _DTMF_RETRIES_BY_CALL.pop(CallSid, None)
            first_step, first_prompt = STEPS_BY_OUTCOME[outcome][0]
            qs = urlencode({
                "visit_id": visit_id,
                "customer_id": customer_id,
                "attempt_no": attempt_no,
                "outcome": outcome,
                "step": first_step,
            })
            details_url = f"{BASE_URL}/voice/details?{qs}"
            twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Gather input="speech" speechTimeout="auto" language="en-IN" speechModel="phone_call"
          action="{escape(details_url)}"
          method="POST">
    <Say voice="Polly.Aditi">{escape(first_prompt)}</Say>
  </Gather>
  <Say voice="Polly.Aditi">We didn't catch that. Our team will follow up shortly.</Say>
  <Hangup/>
</Response>"""
            return Response(content=twiml, media_type="application/xml")

        _DTMF_RETRIES_BY_CALL.pop(CallSid, None)
        if outcome == "needs_human_followup" and result.get("prompt_message"):
            msg = result["prompt_message"]
        else:
            msg = {
                "confirmed": "Your visit is confirmed with all details noted. Thank you.",
                "cancelled_and_promoted": "Your visit is cancelled and we have released your slot.",
                "reschedule_requested": "We noted your reschedule request and details. Our team will confirm a slot.",
                "safety_escalation": "Please unplug the appliance immediately. An urgent safety team has been alerted.",
                "do_not_call_opt_out": "Understood. You have been added to our Do Not Call list.",
                "retry_scheduled": "We didn't hear a response. We will try calling you again later.",
                "faq_unknown_cost": "Our team will share the exact cost estimate shortly.",
                "needs_human_followup": "Too many invalid keys. Routing to human follow-up.",
            }.get(outcome, "We logged your response and will follow up shortly.")
    except Exception as exc:
        import traceback
        traceback.print_exc()
        print(
            f"[ERROR] /voice/outcome failed for CallSid={CallSid} "
            f"after {(time.perf_counter()-t0)*1000:.1f}ms: {exc}"
        )
        msg = "We received your response, and our team will follow up shortly."

    twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Say voice="Polly.Aditi">{escape(msg)}</Say>
  <Hangup/>
</Response>"""
    return Response(content=twiml, media_type="application/xml")


@app_api.post("/voice/details")
def handle_details(
    background_tasks: BackgroundTasks,
    CallSid: str = Form(...),
    SpeechResult: str | None = Form(default=None),
    visit_id: int = 1,
    customer_id: int = 1,
    attempt_no: int = 1,
    outcome: str = "confirmed",
    step: str = "problem",
    acc: str = "",
):
    t0 = time.perf_counter()
    text = (SpeechResult or "").strip()
    combined = f"{acc} | {text}".strip(" |") if text else acc

    # Fast-path: safety first, stop collecting details
    if _DANGER_PATTERN.search(text):
        return _safety_response(background_tasks, {
            "call_id": CallSid,
            "visit_id": visit_id,
            "customer_id": customer_id,
            "attempt_no": attempt_no,
            "transcript": combined,
        })

    # Customer pressed 1 but now says they won't be home: switch to reschedule
    if outcome == "confirmed" and _NOT_HOME_PATTERN.search(text):
        background_tasks.add_task(_log_safely, {
            "call_id": CallSid,
            "visit_id": visit_id,
            "customer_id": customer_id,
            "attempt_no": attempt_no,
            "transcript": combined,
            "outcome": "reschedule_requested",
            "schedule_status": "needs_human_followup",
            "requires_human_followup": True,
        })
        first_step, first_prompt = STEPS_BY_OUTCOME["reschedule_requested"][0]
        qs = urlencode({
            "visit_id": visit_id,
            "customer_id": customer_id,
            "attempt_no": attempt_no,
            "outcome": "reschedule_requested",
            "step": first_step,
            "acc": combined,
        })
        return Response(
            content=_build_gather_twiml(
                action_url=f"{BASE_URL}/voice/details?{qs}",
                prompt_text=f"Okay, we will not treat tomorrow's visit as confirmed. {first_prompt}",
            ),
            media_type="application/xml",
        )

    steps = STEPS_BY_OUTCOME.get(outcome, STEPS_BY_OUTCOME["confirmed"])
    step_keys = [k for k, _ in steps]
    idx = step_keys.index(step) if step in step_keys else 0

    if idx < len(steps) - 1:
        next_step, next_prompt = steps[idx + 1]
        qs = urlencode({
            "visit_id": visit_id,
            "customer_id": customer_id,
            "attempt_no": attempt_no,
            "outcome": outcome,
            "step": next_step,
            "acc": combined,
        })
        next_url = f"{BASE_URL}/voice/details?{qs}"
        twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Gather input="speech" speechTimeout="auto" language="en-IN" speechModel="phone_call"
          action="{escape(next_url)}"
          method="POST">
    <Say voice="Polly.Aditi">{escape(next_prompt)}</Say>
  </Gather>
  <Say voice="Polly.Aditi">We didn't catch that. Our team will follow up shortly.</Say>
  <Hangup/>
</Response>"""
        print(
            f"[TIMING] /voice/details step={step}->{next_step} "
            f"{(time.perf_counter()-t0)*1000:.1f}ms"
        )
        return Response(content=twiml, media_type="application/xml")

    try:
        state = {
            "call_id": CallSid,
            "visit_id": visit_id,
            "customer_id": customer_id,
            "attempt_no": attempt_no,
            "outcome": outcome,
            "transcript": combined,
            "trace": [],
        }
        t_agent = time.perf_counter()
        detail_update = detail_agent_node(state)
        state.update(detail_update)
        t_log = time.perf_counter()
        log_call_node(state)
        t_end = time.perf_counter()

        print(
            f"[DEBUG] /voice/details CallSid={CallSid} "
            f"extracted={state.get('extracted_details')} complete={state.get('details_complete')} "
            f"agent_ms={(t_log-t_agent)*1000:.1f} log_ms={(t_end-t_log)*1000:.1f} "
            f"total_ms={(t_end-t0)*1000:.1f}"
        )

        if state.get("details_complete"):
            msg = "Thank you. We have saved all your details."
        else:
            msg = "Thank you. We saved what you shared, and our team will confirm the remaining details."
    except Exception as exc:
        print(
            f"[ERROR] /voice/details failed for CallSid={CallSid} "
            f"after {(time.perf_counter()-t0)*1000:.1f}ms: {exc}"
        )
        msg = "We received your details, and our team will follow up shortly."

    twiml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Say voice="Polly.Aditi">{escape(msg)}</Say>
  <Hangup/>
</Response>"""
    return Response(content=twiml, media_type="application/xml")