from typing import TypedDict

class ExtractedDetails(TypedDict, total=False):
    appliance_problem: str | None
    address_landmark: str | None
    preferred_time_slot: str | None
    preferred_date: str | None
    language: str

class CallState(TypedDict, total=False):
    call_id: str
    visit_id: int
    customer_id: int
    do_not_call: bool
    attempt_no: int
    dtmf_key: str | None
    dtmf_retries: int
    prompt_message: str | None
    transcript: str | None
    rag_answer: str | None
   

    # Agent 1: Calling Agent
    calling_prompt: str
    calling_reply: str
    call_answered: bool

    # Agent 2: Detail Agent (Hindi/English -> JSON)
    extracted_details: ExtractedDetails
    details_complete: bool

    # Agent 3: Decision Agent
    intent: str
    decision_reason: str
    requires_human: bool
    outcome: str
    promoted_waitlist_id: int | None
    error: str | None
    trace: list[dict]

    # Agent 3: SQL Scheduling Handoff (MongoDB call_logs -> PostgreSQL)
    schedule_status: str | None
    scheduled_date: str | None
    scheduled_time_slot: str | None
    technician_id: int | None
    schedule_conflict: bool