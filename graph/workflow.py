from graph.agents import calling_agent_node, decision_agent_node, detail_agent_node
from graph.nodes import (
    agent3_schedule_node,
    answer_faq_node,
    apply_outcome_node,
    check_dnc_node,
    log_call_node,
)
from graph.state import CallState

VALID_DTMF_KEYS = {"1", "2", "3"}


def _is_invalid_dtmf_only(state: CallState) -> bool:
    dtmf = (state.get("dtmf_key") or "").strip()
    transcript = (state.get("transcript") or "").strip()
    return bool(dtmf) and dtmf not in VALID_DTMF_KEYS and not transcript


def _route_after_dnc(state: CallState) -> str:
    return "log_call" if state.get("outcome") == "do_not_call_skip" else "calling_agent"


def _route_after_calling_agent(state: CallState) -> str:
    # Fast path for Case 1: avoid LLM/detail work on pure invalid DTMF turns
    if _is_invalid_dtmf_only(state):
        return "decision_agent"
    return "answer_faq"


def _route_after_apply_outcome(state: CallState) -> str:
    # Skip intermediate DB logging on reprompts; escalate/final outcomes still log
    if state.get("outcome") == "invalid_key_reprompt":
        return "end"
    return "log_call"


def _route_after_log(state: CallState) -> str:
    # Skip Agent 3 scheduling during intermediate DTMF reprompts or DNC skips
    if state.get("outcome") in ("do_not_call_skip", "invalid_key_reprompt"):
        return "end"
    return "agent3_schedule"


def run_workflow(initial_state: CallState) -> CallState:
    state: CallState = dict(initial_state)

    state.update(check_dnc_node(state))
    if _route_after_dnc(state) == "log_call":
        state.update(log_call_node(state))
        return state

    state.update(calling_agent_node(state))
    if _route_after_calling_agent(state) == "answer_faq":
        state.update(answer_faq_node(state))
        state.update(detail_agent_node(state))

    state.update(decision_agent_node(state))
    state.update(apply_outcome_node(state))

    if _route_after_apply_outcome(state) == "end":
        return state

    state.update(log_call_node(state))

    if _route_after_log(state) == "agent3_schedule":
        state.update(agent3_schedule_node(state))

    return state


def build_workflow():
    try:
        from langgraph.graph import END, StateGraph

        graph = StateGraph(CallState)
        for name, fn in [
            ("check_dnc", check_dnc_node),
            ("calling_agent", calling_agent_node),
            ("answer_faq", answer_faq_node),
            ("detail_agent", detail_agent_node),
            ("decision_agent", decision_agent_node),
            ("apply_outcome", apply_outcome_node),
            ("log_call", log_call_node),
            ("agent3_schedule", agent3_schedule_node),
        ]:
            graph.add_node(name, fn)

        graph.set_entry_point("check_dnc")
        graph.add_conditional_edges(
            "check_dnc",
            _route_after_dnc,
            {"log_call": "log_call", "calling_agent": "calling_agent"},
        )
        graph.add_conditional_edges(
            "calling_agent",
            _route_after_calling_agent,
            {"answer_faq": "answer_faq", "decision_agent": "decision_agent"},
        )
        graph.add_edge("answer_faq", "detail_agent")
        graph.add_edge("detail_agent", "decision_agent")
        graph.add_edge("decision_agent", "apply_outcome")
        graph.add_conditional_edges(
            "apply_outcome",
            _route_after_apply_outcome,
            {"log_call": "log_call", "end": END},
        )
        graph.add_conditional_edges(
            "log_call",
            _route_after_log,
            {"agent3_schedule": "agent3_schedule", "end": END},
        )
        graph.add_edge("agent3_schedule", END)
        return graph.compile()
    except ImportError:
        class _FallbackApp:
            def invoke(self, state: CallState) -> CallState:
                return run_workflow(state)

        return _FallbackApp()