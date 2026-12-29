from datetime import date, datetime, timedelta, timezone
import json
import os
import re
import psycopg2
from psycopg2 import errors
from pymongo import MongoClient
from data.gemini_rest import generate_gemini
from data.rag_retriever import FaqRetriever
from graph.state import CallState
from dotenv import load_dotenv

load_dotenv()

MAX_ATTEMPTS = 3
MAX_DTMF_RETRIES = 2
_retriever: FaqRetriever | None = None
_MONGO_CLIENT: MongoClient | None = None


def _append_trace(state: CallState, step: str, detail: str) -> list[dict]:
    trace = list(state.get("trace") or [])
    trace.append({"step": step, "detail": detail, "ts": datetime.now(timezone.utc).isoformat()})
    return trace


def _get_retriever() -> FaqRetriever:
    global _retriever
    if _retriever is None:
        _retriever = FaqRetriever()
    return _retriever


def _pg_conn():
    return psycopg2.connect(os.environ["POSTGRES_URL"])


def _mongo_col():
    global _MONGO_CLIENT
    if _MONGO_CLIENT is None:
        _MONGO_CLIENT = MongoClient(os.environ["MONGO_URI"], serverSelectionTimeoutMS=3000)
    db_name = os.getenv("MONGO_DB", "repair_service_logs")
    return _MONGO_CLIENT[db_name]["call_logs"]


def log_call_node(state: CallState) -> CallState:
    if state.get("outcome") == "invalid_key_reprompt":
        return {"trace": _append_trace(state, "mongo_log", "Skipped intermediate DTMF reprompt log")}

    now = datetime.now(timezone.utc)
    doc = {
        "call_id": state.get("call_id"),
        "visit_id": state.get("visit_id"),
        "customer_id": state.get("customer_id"),
        "attempt_no": state.get("attempt_no", 1),
        "do_not_call": bool(state.get("do_not_call", False)),
        "dtmf_key": state.get("dtmf_key"),
        "dtmf_retries": int(state.get("dtmf_retries") or 0),
        "prompt_message": state.get("prompt_message"),
        "transcript": state.get("transcript"),
        "extracted_details": state.get("extracted_details") or {},
        "details_complete": state.get("details_complete", False),
        "outcome": state.get("outcome"),
        "requires_human": bool(state.get("requires_human", False)),
        "rag_used": bool(state.get("rag_answer")),
        "error": state.get("error"),
        "trace": state.get("trace", []),
        "created_at": now,
    }
    _mongo_col().insert_one(doc)

    log_entry = {**doc, "created_at": now.isoformat()}
    log_entry.pop("_id", None)
    with open("call_details.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(log_entry, ensure_ascii=False) + "\n")

    return {"trace": _append_trace(state, "mongo_log", "Saved call_logs document")}


def _fetch_latest_agent2_log(call_id: str | None, visit_id: int | None) -> dict | None:
    col = _mongo_col()
    if call_id:
        doc = col.find_one({"call_id": call_id}, sort=[("created_at", -1), ("_id", -1)])
        if doc:
            return doc
    if visit_id is not None:
        return col.find_one({"visit_id": visit_id}, sort=[("created_at", -1), ("_id", -1)])
    return None


def _parse_preferred_date(raw: str | None, ref_date: date | None = None) -> date | None:
    if not raw:
        return None
    val = raw.strip().lower()
    base = ref_date or datetime.now(timezone.utc).date()
    if val == "today":
        return base
    if val in ("tomorrow", "kal"):
        return base + timedelta(days=1)
    if val == "parso":
        return base + timedelta(days=2)
    cleaned = re.sub(r"\b(\d{1,2})(st|nd|rd|th)\b", r"\1", val)
    for fmt in ("%d %B", "%d %b", "%B %d", "%b %d", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(cleaned, fmt).date()
            if fmt in ("%d %B", "%d %b", "%B %d", "%b %d"):
                parsed = parsed.replace(year=base.year)
                if parsed < base - timedelta(days=7):
                    parsed = parsed.replace(year=base.year + 1)
            return parsed
        except ValueError:
            continue
    return None


def _normalize_slot(raw: str | None) -> str | None:
    if not raw:
        return None
    val = raw.strip().lower()
    if val.startswith("ambiguous"):
        return None
    if val in ("morning", "subah"):
        return "09:00-12:00"
    if val in ("evening", "shaam"):
        return "17:00-20:00"
    return raw.strip()


def agent3_schedule_node(state: CallState) -> CallState:
    call_id = state.get("call_id")
    visit_id = state.get("visit_id")
    if visit_id is None:
        return {
            "schedule_status": "missing_visit_id",
            "schedule_conflict": False,
            "trace": _append_trace(state, "agent3_schedule", "Missing visit_id"),
        }

    doc = _fetch_latest_agent2_log(call_id, visit_id)
    state_details = state.get("extracted_details") or {}
    mongo_details = (doc or {}).get("extracted_details") or {}
    details = state_details if any(v is not None for v in state_details.values()) else mongo_details

    outcome = state.get("outcome") or (doc or {}).get("outcome") or "needs_human_followup"
    effective_call_id = call_id or (doc or {}).get("call_id")

    problem = details.get("appliance_problem")
    landmark = details.get("address_landmark")
    target_date = _parse_preferred_date(details.get("preferred_date"))
    target_slot = _normalize_slot(details.get("preferred_time_slot"))

    conn = _pg_conn()
    status = "skipped"
    conflict = False
    assigned_tech_id = None

    try:
        with conn:
            with conn.cursor() as cur:
                if effective_call_id:
                    cur.execute(
                        "SELECT applied_status FROM scheduling_events WHERE call_id = %s;",
                        (effective_call_id,),
                    )
                    existing = cur.fetchone()
                    if existing:
                        return {
                            "extracted_details": details,
                            "schedule_status": existing[0],
                            "schedule_conflict": False,
                            "trace": _append_trace(state, "agent3_schedule", f"Idempotent skip ({existing[0]})"),
                        }

                cur.execute(
                    """
                    SELECT COALESCE(fs.technician_id, v.technician_id)
                    FROM visits v
                    LEFT JOIN final_schedule fs ON fs.visit_id = v.visit_id
                    WHERE v.visit_id = %s;
                    """,
                    (visit_id,),
                )
                row = cur.fetchone()
                assigned_tech_id = row[0] if row else None

                cur.execute(
                    """
                    UPDATE visits
                    SET appliance_problem = COALESCE(%s, appliance_problem),
                        address_landmark = COALESCE(%s, address_landmark)
                    WHERE visit_id = %s;
                    """,
                    (problem, landmark, visit_id),
                )

                if outcome == "confirmed":
                    cur.execute("UPDATE visits SET status = 'confirmed' WHERE visit_id = %s;", (visit_id,))
                    cur.execute("UPDATE final_schedule SET status = 'confirmed' WHERE visit_id = %s;", (visit_id,))
                    status = "confirmed"

                elif outcome == "reschedule_requested":
                    if target_date and target_slot and assigned_tech_id is not None:
                        try:
                            cur.execute("SAVEPOINT reschedule_slot;")
                            cur.execute(
                                """
                                UPDATE final_schedule
                                SET visit_date = %s, time_slot = %s, status = 'rescheduled'
                                WHERE visit_id = %s;
                                """,
                                (target_date, target_slot, visit_id),
                            )
                            cur.execute(
                                """
                                UPDATE visits
                                SET visit_date = %s, time_slot = %s, status = 'rescheduled'
                                WHERE visit_id = %s;
                                """,
                                (target_date, target_slot, visit_id),
                            )
                            cur.execute("RELEASE SAVEPOINT reschedule_slot;")
                            status = "rescheduled"
                        except errors.UniqueViolation:
                            cur.execute("ROLLBACK TO SAVEPOINT reschedule_slot;")
                            conflict = True
                            status = "conflict_needs_review"
                            cur.execute("UPDATE visits SET status = 'needs_human_followup' WHERE visit_id = %s;", (visit_id,))
                    else:
                        status = "incomplete_slot_needs_review"
                        cur.execute("UPDATE visits SET status = 'needs_human_followup' WHERE visit_id = %s;", (visit_id,))

                elif outcome in (
                    "cancelled_and_promoted",
                    "cancelled_slot_conflict",
                    "do_not_call_opt_out",
                    "invalid_key_reprompt",
                ):
                    status = outcome

                else:
                    status = "needs_human_followup"
                    cur.execute("UPDATE visits SET status = 'needs_human_followup' WHERE visit_id = %s;", (visit_id,))

                if effective_call_id:
                    cur.execute(
                        """
                        INSERT INTO scheduling_events (call_id, visit_id, outcome, applied_status)
                        VALUES (%s, %s, %s, %s)
                        ON CONFLICT (call_id) DO NOTHING;
                        """,
                        (effective_call_id, visit_id, outcome, status),
                    )
    finally:
        conn.close()

    if doc and doc.get("_id") is not None:
        _mongo_col().update_one(
            {"_id": doc["_id"]},
            {
                "$set": {
                    "agent3_processed": True,
                    "agent3_status": status,
                    "agent3_processed_at": datetime.now(timezone.utc),
                }
            },
        )

    return {
        "extracted_details": details,
        "schedule_status": status,
        "scheduled_date": target_date.isoformat() if target_date else None,
        "scheduled_time_slot": target_slot,
        "technician_id": assigned_tech_id,
        "schedule_conflict": conflict,
        "trace": _append_trace(state, "agent3_schedule", f"status={status}, conflict={conflict}"),
    }


def check_dnc_node(state: CallState) -> CallState:
    if state.get("do_not_call"):
        return {
            "outcome": "do_not_call_skip",
            "requires_human": False,
            "trace": _append_trace(state, "check_dnc", "Skipped dial due to do_not_call=True"),
        }
    return {
        "attempt_no": state.get("attempt_no", 1),
        "trace": _append_trace(state, "check_dnc", "Cleared for outbound call"),
    }


def answer_faq_node(state: CallState) -> CallState:
    transcript = (state.get("transcript") or "").strip()
    if not transcript:
        return {"trace": _append_trace(state, "rag", "No transcript question")}

    chunks = _get_retriever().query(transcript, k=2)
    context = "\n---\n".join(chunks) if chunks else "No matching FAQ or price list entries found."

    prompt = (
        "You are a concise voice-agent FAQ assistant for appliance service calls.\n"
        "Answer the customer's question strictly using the FAQ/price list context below.\n"
        "If exact repair pricing or an answer is missing from the context, say clearly that it is not listed "
        "and needs technician inspection or human follow-up. Do not invent prices or policies.\n\n"
        f"Context:\n{context}\n\n"
        f"Customer question: {transcript}"
    )

    llm_answer = generate_gemini(prompt)
    answer = llm_answer or context
    mode = "gemini_rest" if llm_answer else "raw_chunks_fallback"

    return {
        "rag_answer": answer,
        "trace": _append_trace(state, "rag", f"Retrieved {len(chunks)} FAQ chunks ({mode})"),
    }


RULES = [
    ("safety_escalation", ("burning smell", "smoke", "fire", "sparking"), "Immediate safety alert triggered"),
    ("dnc_opt_out", ("do not call", "don't call", "stop calling"), "Customer requested Do Not Call"),
]

DTMF_MAP = {
    "1": ("confirmed", "Confirmed via DTMF 1"),
    "2": ("cancelled", "Cancelled via DTMF 2"),
    "3": ("reschedule_requested", "Reschedule requested via DTMF 3"),
}


def resolve_intent(dtmf_key: str | None, transcript: str | None) -> tuple[str, str]:
    text = (transcript or "").lower().strip()

    for intent, keywords, reason in RULES:
        if any(k in text for k in keywords):
            return intent, reason

    if text:
        if dtmf_key == "1" and any(k in text for k in ("not be home", "won't be home", "cancel")):
            return "cancel_override", "Transcript overrode DTMF 1 confirmation"
        if any(k in text for k in ("after lunch", "maybe", "sometime")):
            return "reschedule_requested", "Ambiguous time slot needs clarification"
        if "how much" in text or "repair cost" in text:
            return "faq_unknown_cost", "Provided inspection fee; exact repair cost unknown until visit"

    if dtmf_key is not None:
        return DTMF_MAP.get(dtmf_key, ("invalid_dtmf", f"Unsupported DTMF key: {dtmf_key}"))

    return "no_answer", "Customer did not answer"


def _cancel_and_promote(cur, visit_id: int) -> tuple[str, int | None]:
    outcome = "cancelled_and_promoted"
    cur.execute("UPDATE visits SET status = 'cancelled' WHERE visit_id = %s;", (visit_id,))
    cur.execute(
        """
        DELETE FROM final_schedule
        WHERE visit_id = %s
        RETURNING technician_id, visit_date, time_slot;
        """,
        (visit_id,),
    )
    freed = cur.fetchone()
    promoted_id = None

    if freed:
        tech_id, v_date, slot = freed
        cur.execute(
            """
            SELECT waitlist_id, customer_id
            FROM waitlist
            WHERE visit_date = %s AND status = 'waiting'
            ORDER BY (preferred_slot = %s) DESC, waitlist_id ASC
            LIMIT 1
            FOR UPDATE SKIP LOCKED;
            """,
            (v_date, slot),
        )
        cand = cur.fetchone()
        if cand:
            w_id, w_cust_id = cand
            try:
                cur.execute("SAVEPOINT promote_slot;")
                cur.execute(
                    """
                    INSERT INTO final_schedule
                        (visit_id, technician_id, customer_id, visit_date, time_slot, status)
                    VALUES (%s, %s, %s, %s, %s, 'tentative');
                    """,
                    (visit_id, tech_id, w_cust_id, v_date, slot),
                )
                cur.execute(
                    "UPDATE waitlist SET status = 'promoted' WHERE waitlist_id = %s;",
                    (w_id,),
                )
                cur.execute("RELEASE SAVEPOINT promote_slot;")
                promoted_id = w_id
            except errors.UniqueViolation:
                cur.execute("ROLLBACK TO SAVEPOINT promote_slot;")
                outcome = "cancelled_slot_conflict"

    return outcome, promoted_id


def apply_outcome_node(state: CallState) -> CallState:
    if state.get("outcome") == "do_not_call_skip":
        return state

    visit_id = state["visit_id"]
    customer_id = state["customer_id"]
    attempt_no = state.get("attempt_no", 1)
    dtmf = (state.get("dtmf_key") or "").strip() or None
    transcript = state.get("transcript")
    retries = int(state.get("dtmf_retries") or 0)

    intent = state.get("intent")
    reason = state.get("decision_reason")
    if not intent:
        intent, reason = resolve_intent(dtmf, transcript)

    promoted_id = None
    prompt_message = None
    requires_human = False
    next_retries = retries
    record_response = True

    conn = _pg_conn()
    try:
        with conn:
            with conn.cursor() as cur:
                if intent == "confirmed":
                    outcome = "confirmed"
                    answered = True
                    cur.execute("UPDATE visits SET status = 'confirmed' WHERE visit_id = %s;", (visit_id,))
                    cur.execute("UPDATE final_schedule SET status = 'confirmed' WHERE visit_id = %s;", (visit_id,))

                elif intent in ("cancelled", "cancel_override"):
                    answered = True
                    outcome, promoted_id = _cancel_and_promote(cur, visit_id)

                elif intent == "reschedule_requested":
                    outcome = "reschedule_requested"
                    answered = True
                    cur.execute("UPDATE visits SET status = 'reschedule_requested' WHERE visit_id = %s;", (visit_id,))

                elif intent == "safety_escalation":
                    outcome = "safety_escalation"
                    answered = True
                    requires_human = True
                    cur.execute("UPDATE visits SET status = 'safety_escalation' WHERE visit_id = %s;", (visit_id,))

                elif intent == "dnc_opt_out":
                    outcome = "do_not_call_opt_out"
                    answered = True
                    cur.execute("UPDATE customers SET do_not_call = TRUE WHERE customer_id = %s;", (customer_id,))
                    cur.execute("UPDATE visits SET status = 'cancelled' WHERE visit_id = %s;", (visit_id,))

                elif intent == "invalid_dtmf":
                    answered = True
                    next_retries = retries + 1
                    if retries < MAX_DTMF_RETRIES:
                        outcome = "invalid_key_reprompt"
                        requires_human = False
                        record_response = False
                        prompt_message = (
                            f"Wrong key '{dtmf}'. Please press 1 to confirm, "
                            f"2 to cancel, or 3 to reschedule."
                        )
                    else:
                        outcome = "needs_human_followup"
                        requires_human = True
                        prompt_message = "Too many invalid keys. Routing to human follow-up."
                        cur.execute("UPDATE visits SET status = 'needs_human_followup' WHERE visit_id = %s;", (visit_id,))

                elif intent == "faq_unknown_cost":
                    outcome = "faq_unknown_cost"
                    answered = True

                else:  # no_answer
                    answered = False
                    outcome = "needs_human_followup" if attempt_no >= MAX_ATTEMPTS else "retry_scheduled"
                    requires_human = outcome == "needs_human_followup"
                    cur.execute("UPDATE visits SET status = %s WHERE visit_id = %s;", (outcome, visit_id))

                if record_response:
                    cur.execute(
                        """
                        INSERT INTO call_responses
                            (visit_id, customer_id, attempt_no, answered, dtmf_key, outcome)
                        VALUES (%s, %s, %s, %s, %s, %s);
                        """,
                        (visit_id, customer_id, attempt_no, answered, dtmf, outcome),
                    )

        return {
            "intent": intent,
            "decision_reason": reason,
            "outcome": outcome,
            "dtmf_retries": next_retries,
            "prompt_message": prompt_message,
            "requires_human": requires_human,
            "promoted_waitlist_id": promoted_id,
            "trace": _append_trace(
                state,
                "apply_outcome",
                f"intent={intent}, outcome={outcome}, retries={next_retries}, reason={reason}",
            ),
        }
    finally:
        conn.close()