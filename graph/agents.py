import json
import re
from typing import Any
from graph.state import CallState, ExtractedDetails
from data.gemini_rest import generate_gemini

CALLING_SCRIPT = (
    "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule, "
    "or share your details in Hindi or English."
)

VALID_LANGUAGES = {"hi", "en", "hinglish", "unknown"}

DATE_PATTERN = re.compile(
    r"\b(?:"
    r"\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|january|feb|february|mar|march|apr|april|may|jun|june|jul|july|aug|august|sep|sept|september|oct|october|nov|november|dec|december)"
    r"|(?:jan|january|feb|february|mar|march|apr|april|may|jun|june|jul|july|aug|august|sep|sept|september|oct|october|nov|november|dec|december)\s+\d{1,2}(?:st|nd|rd|th)?"
    r"|kal|parso|today|tomorrow"
    r"|agle\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    r")\b",
    re.IGNORECASE,
)

TIME_PATTERN = re.compile(
    r"\b\d{1,2}(?::\d{2})?\s*-?\s*(?:a\.?m\.?|p\.?m\.?|baje)"
    r"(?:\s*(?:to|-)\s*\d{1,2}(?::\d{2})?\s*-?\s*(?:a\.?m\.?|p\.?m\.?|baje))?",
    re.IGNORECASE,
)

LANDMARK_PATTERN = re.compile(
    r"(?:near|opposite|gate\s*\d+|pillar\s*\d+|block\s*[a-z0-9]+|ke paas|ke saamne)\s+[a-z0-9\s]+",
    re.IGNORECASE,
)


def calling_agent_node(state: CallState) -> CallState:
    dtmf = (state.get("dtmf_key") or "").strip()
    transcript = (state.get("transcript") or "").strip()
    answered = bool(dtmf or transcript)

    replies = {
        "1": "Thanks, checking your confirmation details.",
        "2": "Understood, processing your cancellation.",
        "3": "Sure, let's capture your preferred reschedule details.",
    }
    reply = replies.get(dtmf) or (
        "Got it, noting your response." if answered else "No answer recorded."
    )
    trace = list(state.get("trace") or [])
    trace.append({
        "step": "calling_agent",
        "detail": f"answered={answered}, dtmf={dtmf or None}",
    })
    return {
        "calling_prompt": CALLING_SCRIPT,
        "calling_reply": reply,
        "call_answered": answered,
        "trace": trace,
    }


def _parse_json_object(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _normalize_language(lang: Any, fallback_text: str, low: str) -> str:
    if isinstance(lang, str):
        norm = lang.strip().lower()
        if norm in VALID_LANGUAGES:
            return norm
    has_devanagari = bool(re.search(r"[\u0900-\u097f]", fallback_text))
    hinglish_markers = ("haan", "kal", "parso", "subah", "shaam", "baje", "paas", "saamne", "kharcha", "thanda", "pani")
    has_hinglish = any(re.search(rf"\b{re.escape(w)}\b", low) for w in hinglish_markers)
    if has_devanagari:
        return "hi"
    if has_hinglish:
        return "hinglish"
    return "en" if fallback_text.strip() else "unknown"


def _extract_details_heuristic(text: str) -> ExtractedDetails:
    low = text.lower()
    problem = next(
        (label for kw, label in [
            ("burning", "burning_smell"), ("smell", "burning_smell"), ("smoke", "burning_smell"),
            ("leak", "water_leakage"), ("pani", "water_leakage"),
            ("ac", "ac_not_cooling"), ("thanda", "ac_not_cooling"),
            ("microwave", "power_issue"), ("fridge", "cooling_issue"),
        ] if re.search(rf"\b{re.escape(kw)}\b", low)),
        None,
    )

    landmark_match = LANDMARK_PATTERN.search(low)
    date_match = DATE_PATTERN.search(low)

    slot = next(
        (s for kw, s in [
            ("after lunch", "ambiguous_after_lunch"), ("maybe", "ambiguous_maybe"),
            ("morning", "morning"), ("subah", "morning"),
            ("evening", "evening"), ("shaam", "evening"),
        ] if kw in low),
        None,
    )
    if not slot:
        time_match = TIME_PATTERN.search(low)
        if time_match:
            slot = re.sub(r"\s+", " ", time_match.group(0)).strip()

    language = _normalize_language(None, text, low)

    return {
        "appliance_problem": problem,
        "address_landmark": landmark_match.group(0).strip() if landmark_match else None,
        "preferred_time_slot": slot,
        "preferred_date": date_match.group(0).strip() if date_match else None,
        "language": language,
    }


def detail_agent_node(state: CallState, llm=None) -> CallState:
    dtmf = (state.get("dtmf_key") or "").strip()
    transcript = (state.get("transcript") or "").strip()
    outcome = state.get("outcome") or ""
    trace = list(state.get("trace") or [])

    if dtmf == "2" and not transcript:
        trace.append({"step": "detail_agent", "detail": "skipped on cancel"})
        return {"extracted_details": {}, "details_complete": False, "trace": trace}

    heuristic = _extract_details_heuristic(transcript) if transcript else {
        "appliance_problem": None,
        "address_landmark": None,
        "preferred_time_slot": None,
        "preferred_date": None,
        "language": "unknown",
    }

    parsed: dict[str, Any] | None = None
    raw_text: str | None = None
    mode = "fallback"

    if transcript:
        prompt = (
            "Extract JSON with keys appliance_problem, address_landmark, preferred_time_slot, "
            "preferred_date, language (language must be one of 'hi', 'en', 'hinglish', 'unknown'; "
            "use null if missing) "
            f"from this customer reply: {transcript!r}"
        )
        raw_text = generate_gemini(prompt, json_mode=True)
        parsed = _parse_json_object(raw_text)
        if parsed is not None:
            mode = "gemini_rest"
        elif llm is not None:
            raw_llm = llm.invoke(prompt)
            content = getattr(raw_llm, "content", str(raw_llm))
            parsed = _parse_json_object(content)
            if parsed is not None:
                mode = "llm_fallback"

    low = transcript.lower()
    details: ExtractedDetails = {
        "appliance_problem": (parsed or {}).get("appliance_problem") or heuristic["appliance_problem"],
        "address_landmark": (parsed or {}).get("address_landmark") or heuristic["address_landmark"],
        "preferred_time_slot": (parsed or {}).get("preferred_time_slot") or heuristic["preferred_time_slot"],
        "preferred_date": (parsed or {}).get("preferred_date") or heuristic["preferred_date"],
        "language": _normalize_language((parsed or {}).get("language"), transcript, low),
    }

    required = ["appliance_problem", "address_landmark", "preferred_time_slot"]
    if outcome == "reschedule_requested":
        required.append("preferred_date")

    complete = all(bool(details.get(k)) for k in required)
    trace.append({
        "step": "detail_agent",
        "detail": f"complete={complete}, lang={details.get('language')}, mode={mode}",
    })
    return {"extracted_details": details, "details_complete": complete, "trace": trace}


def decision_agent_node(state: CallState) -> CallState:
    dtmf = (state.get("dtmf_key") or "").strip() or None
    transcript = (state.get("transcript") or "").strip()
    low = transcript.lower()
    attempt_no = state.get("attempt_no", 1)
    details = state.get("extracted_details") or {}
    trace = list(state.get("trace") or [])

    if any(k in low for k in ("burning smell", "smoke", "fire", "sparking", "jale hue")):
        intent, reason, human = "safety_escalation", "Appliance safety hazard reported; escalate immediately.", True
    elif any(k in low for k in ("do not call", "don't call", "stop calling")):
        intent, reason, human = "dnc_opt_out", "Customer requested Do Not Call opt-out.", False
    elif dtmf == "1" and any(k in low for k in ("not be home", "won't be home", "cancel")):
        intent, reason, human = "cancel_override", "Transcript contradicted DTMF 1; treat as cancellation.", False
    elif any(k in low for k in ("after lunch", "maybe", "sometime")):
        intent, reason, human = "reschedule_requested", "Ambiguous time slot; needs slot confirmation.", True
    elif "how much" in low or "repair cost" in low or "kharcha" in low:
        intent, reason, human = "faq_unknown_cost", "Final repair cost unknown before inspection; hand off if needed.", True
    elif dtmf is not None and dtmf not in {"1", "2", "3"}:
        intent, reason, human = "invalid_dtmf", f"Unsupported DTMF key {dtmf}; re-prompt or escalate.", attempt_no >= 3
    elif not dtmf and not transcript:
        intent = "needs_human_followup" if attempt_no >= 3 else "retry_scheduled"
        reason = "Max call attempts reached with no answer." if attempt_no >= 3 else "No answer; retry scheduled."
        human = attempt_no >= 3
    elif dtmf == "2":
        intent, reason, human = "cancelled", "Customer cancelled via DTMF 2; promote waitlist.", False
    elif dtmf == "3" or details.get("preferred_time_slot") == "evening":
        intent, reason, human = "reschedule_requested", "Customer requested reschedule with extracted details.", False
    else:
        intent, reason, human = "confirmed", "Visit confirmed with available response details.", False

    trace.append({"step": "decision_agent", "detail": f"intent={intent}, human={human}"})
    return {
        "intent": intent,
        "decision_reason": reason,
        "requires_human": human,
        "trace": trace,
    }