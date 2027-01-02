from langchain_core.messages import AIMessage

from agentic_core.services.guardrail_service import check_query
from agentic_core.state.state import State


async def guardrail_node(state: State) -> dict:
    """Let a valid question through, or end the run with a refusal answer."""
    verdict = await check_query(state.query)
    if verdict.allowed:
        return {"guardrail_passed": True, "trace": ["guardrail: passed"]}

    answer = verdict.reason or "I can't help with that request."
    return {
        "guardrail_passed": False,
        "answer": answer,
        # A refusal is saved too, so that every question in the conversation has its answer.
        "messages": [AIMessage(content=answer)],
        "trace": [f"guardrail: rejected — {verdict.reason}"],
    }
