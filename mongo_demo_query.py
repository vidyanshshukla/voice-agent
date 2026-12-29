import os
from dotenv import load_dotenv
from pymongo import MongoClient

load_dotenv()

col = MongoClient(os.environ["MONGO_URI"])[os.getenv("MONGO_DB", "repair_service_logs")]["call_logs"]
docs = list(col.find(
    {"outcome": {"$in": ["needs_human_followup", "safety_escalation", "invalid_dtmf", "faq_unknown_cost"]}},
    {"_id": 0, "call_id": 1, "visit_id": 1, "outcome": 1, "rag_used": 1, "created_at": 1},
))
for d in docs:
    print(d)