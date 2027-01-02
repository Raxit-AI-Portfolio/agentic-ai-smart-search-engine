from agentic_core.services.contextualize_service import rewrite_question
from agentic_core.state.state import State

# Three question-and-answer pairs: enough for a follow-up, and keeps the prompt short.
HISTORY_MESSAGE_LIMIT = 6


async def contextualize_node(state: State) -> dict:
    """Replace a follow-up question with one that stands on its own."""
    # The last message is the current question.
    earlier_messages = state.messages[:-1][-HISTORY_MESSAGE_LIMIT:]
    if not earlier_messages:
        return {"trace": ["contextualize: first question, kept as is"]}

    standalone_question = await rewrite_question(state.query, earlier_messages)
    return {"query": standalone_question, "trace": [f"contextualize: {standalone_question}"]}
