import os
from datetime import datetime, timezone
from pymongo import MongoClient

HANDOFF_OUTCOMES = {
    "needs_human_followup",
    "safety_escalation",
    "invalid_dtmf",
    "faq_unknown_cost",
}

_client = None
_db_name = None


def get_call_logs_collection():
    global _client, _db_name
    if _client is None:
        uri = os.environ["MONGO_URI"]
        _db_name = os.getenv("MONGO_DB", "repair_service_logs")
        _client = MongoClient(uri, serverSelectionTimeoutMS=5000)
    return _client[_db_name]["call_logs"]


def save_call_log(
    *,
    call_id: str,
    visit_id: int,
    outcome: str,
    transcript: str = "",
    extracted_json: dict | None = None,
    decision: dict | None = None,
    rag_used: bool = False,
    customer_id: int | None = None,
    handoff_reason: str | None = None,
) -> str:
    col = get_call_logs_collection()
    doc = {
        "call_id": call_id,
        "visit_id": visit_id,
        "customer_id": customer_id,
        "outcome": outcome,
        "rag_used": rag_used,
        "transcript": transcript,
        "extracted_json": extracted_json or {},
        "decision": decision or {},
        "human_handoff": outcome in HANDOFF_OUTCOMES,
        "handoff_reason": handoff_reason,
        "created_at": datetime.now(timezone.utc),
    }
    result = col.insert_one(doc)
    return str(result.inserted_id)


def get_latest_call_log(call_id: str | None = None) -> dict | None:
    col = get_call_logs_collection()
    query = {"call_id": call_id} if call_id else {}
    return col.find_one(query, {"_id": 0}, sort=[("created_at", -1)])