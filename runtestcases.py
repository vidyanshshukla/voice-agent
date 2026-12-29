import os
from graph.workflow import build_workflow


def run_case1_reprompt_loop(app) -> None:
    print("=== CASE 1: Invalid DTMF reprompt loop ===")
    state = {
        "call_id": "CA_CASE1_LOOP_001",
        "visit_id": 1,
        "customer_id": 1,
        "do_not_call": False,
        "attempt_no": 1,
        "dtmf_key": "7",
        "dtmf_retries": 0,
        "transcript": "",
    }
    for turn in range(1, 4):
        state = app.invoke(state)
        print(
            f"  Turn {turn}: outcome={state.get('outcome')} "
            f"retries={state.get('dtmf_retries')} "
            f"requires_human={state.get('requires_human')} "
            f"prompt={state.get('prompt_message')}"
        )
        if state.get("outcome") == "needs_human_followup":
            break
        state["dtmf_key"] = "7"


def run_single_cases(app) -> None:
    print("=== CASES 2-8 ===")
    cases = [
        ("CASE_2_NO_ANSWER", 2, 2, False, 3, None, ""),
        ("CASE_3_CONTRADICTION", 1, 1, False, 1, "1", "Actually, I will not be home"),
        ("CASE_4_AMBIGUOUS_SLOT", 1, 1, False, 1, "3", "Come sometime after lunch, maybe"),
        ("CASE_5_FULL_SLOT", 2, 2, False, 1, "3", "Reschedule to tomorrow morning 09:00-12:00"),
        ("CASE_6_BURNING_SMELL", 1, 1, False, 1, "2", "There is a burning smell coming from the AC"),
        ("CASE_7_UNKNOWN_COST", 1, 1, False, 1, "2", "How much will the repair cost?"),
        ("CASE_8_DNC", 1, 1, False, 1, "9", "Do not call me again"),
    ]

    for call_id, visit_id, customer_id, dnc, attempt_no, dtmf_key, transcript in cases:
        res = app.invoke(
            {
                "call_id": call_id,
                "visit_id": visit_id,
                "customer_id": customer_id,
                "do_not_call": dnc,
                "attempt_no": attempt_no,
                "dtmf_key": dtmf_key,
                "dtmf_retries": 0,
                "transcript": transcript,
            }
        )
        print(
            f"  {call_id} -> outcome={res.get('outcome')} "
            f"requires_human={res.get('requires_human')} "
            f"schedule_status={res.get('schedule_status')} "
            f"conflict={res.get('schedule_conflict')}"
        )


def main() -> None:
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

    os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")
    os.environ.setdefault("LANGSMITH_TRACING", "false")

    app = build_workflow()
    run_case1_reprompt_loop(app)
    run_single_cases(app)


if __name__ == "__main__":
    main()