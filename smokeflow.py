import os
import psycopg2
from dotenv import load_dotenv
from pymongo import MongoClient
from graph.workflow import build_workflow

load_dotenv()

app = build_workflow()

conn = psycopg2.connect(os.environ["POSTGRES_URL"])
try:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT v.visit_id, v.customer_id, c.do_not_call
            FROM visits v
            JOIN customers c ON c.customer_id = v.customer_id
            WHERE NOT c.do_not_call AND v.status = 'pending_confirmation'
            ORDER BY v.visit_id
            LIMIT 1;
            """
        )
        v_id, c_id, _ = cur.fetchone()

        cur.execute("SELECT customer_id, do_not_call FROM customers WHERE do_not_call = TRUE LIMIT 1;")
        dnc_cid, dnc_flag = cur.fetchone()
finally:
    conn.close()

r1 = app.invoke(
    {
        "call_id": "flow-dnc",
        "visit_id": v_id,
        "customer_id": dnc_cid,
        "do_not_call": dnc_flag,
        "attempt_no": 1,
    }
)
r2 = app.invoke(
    {
        "call_id": "flow-confirm",
        "visit_id": v_id,
        "customer_id": c_id,
        "do_not_call": False,
        "attempt_no": 1,
        "dtmf_key": "1",
        "transcript": "What is the AC inspection fee?",
    }
)

print("DNC:", r1.get("outcome"), [t["step"] for t in r1.get("trace", [])])
print("CONFIRM:", r2.get("outcome"), bool(r2.get("rag_answer")), [t["step"] for t in r2.get("trace", [])])

db = MongoClient(os.environ["MONGO_URI"])[os.getenv("MONGO_DB", "repair_service_logs")]
logs = list(db.call_logs.find({"call_id": {"$in": ["flow-dnc", "flow-confirm"]}}, {"_id": 0, "call_id": 1, "outcome": 1, "rag_used": 1}))
print("MONGO:", logs)