import os
from dotenv import load_dotenv
load_dotenv()
from db.mongo_client import save_call_log, get_latest_call_log

# 1. Normal call log (should NOT appear in mongo_demo_query.py)
normal_id = save_call_log(
    call_id="mock_normal_001",
    visit_id=1,
    customer_id=13,
    outcome="confirmed",
    rag_used=False,
    transcript="Customer pressed 1 to confirm tomorrow's AC visit.",
    extracted_json={"intent": "confirm", "slot": "09:00-10:30"},
    decision={"action": "keep_slot", "reason": "Customer confirmed tomorrow's visit."},
)

# 2. Handoff call log (SHOULD appear in mongo_demo_query.py)
handoff_id = save_call_log(
    call_id="mock_handoff_002",
    visit_id=8,
    customer_id=8,
    outcome="safety_escalation",
    rag_used=False,
    handoff_reason="Burning smell reported from appliance",
    transcript="Appliance has a burning smell.",
    extracted_json={"urgency": "high", "symptom": "burning_smell"},
    decision={"action": "human_handoff", "reason": "Urgent safety hazard detected."},
)

print("Inserted:", normal_id, handoff_id)
print("Latest handoff doc:", get_latest_call_log("mock_handoff_002"))