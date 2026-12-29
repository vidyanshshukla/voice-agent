import os
from graph.workflow import build_workflow


def main() -> None:
    # Load .env if present and python-dotenv is installed
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

    os.environ.setdefault(
        "POSTGRES_URL",
        "postgresql://postgres:Aditya%4012@localhost:5432/repair_service",
    )

    visit_id = int(os.getenv("SMOKE_VISIT_ID", "1"))
    customer_id = int(os.getenv("SMOKE_CUSTOMER_ID", "1"))

    app = build_workflow()
    payload = {
        "call_id": "CA_SMOKE_001",
        "visit_id": visit_id,
        "customer_id": customer_id,
        "attempt_no": 1,
        "dtmf_key": "3",
        "transcript": "Reschedule to tomorrow morning near gate 2, AC not cooling",
    }

    res1 = app.invoke(payload)
    print("Run 1:", {
        "outcome": res1.get("outcome"),
        "schedule_status": res1.get("schedule_status"),
        "scheduled_date": res1.get("scheduled_date"),
        "scheduled_time_slot": res1.get("scheduled_time_slot"),
        "schedule_conflict": res1.get("schedule_conflict"),
    })

    res2 = app.invoke(payload)
    print("Run 2 (idempotent):", {
        "schedule_status": res2.get("schedule_status"),
        "schedule_conflict": res2.get("schedule_conflict"),
    })


if __name__ == "__main__":
    main()