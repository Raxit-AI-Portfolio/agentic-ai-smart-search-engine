"""Live checks of follow-up questions.

The rewrite tests need the LiteLLM gateway. The two-turn test needs the whole stack, MCP servers included.
"""

import uuid

from langchain_core.messages import AIMessage, HumanMessage

from agentic_core.graph import chat_graph
from agentic_core.services.auth_service import build_initial_state
from agentic_core.services.contextualize_service import rewrite_question
from agentic_core.state.state import RunContext
from frontend.graph_runner import build_turn_input

EARLIER_MESSAGES = [HumanMessage("What is the status of order 1?"), AIMessage("Order 1 is delivered.")]


async def test_follow_up_gets_the_missing_order_number() -> None:
    """A follow-up is completed from the conversation."""
    standalone_question = await rewrite_question("How was it paid?", EARLIER_MESSAGES)

    assert "order 1" in standalone_question.lower()


async def test_standalone_question_is_unchanged() -> None:
    """A complete question is returned as it was asked."""
    question = "What is the status of order 2?"

    assert await rewrite_question(question, EARLIER_MESSAGES) == question


async def test_new_topic_does_not_take_over_old_context() -> None:
    """A question on a new topic gets nothing from the conversation."""
    standalone_question = await rewrite_question("What is the return policy for electronics?", EARLIER_MESSAGES)

    assert "order 1" not in standalone_question.lower()


async def test_follow_up_is_answered_in_the_same_conversation(auth_tokens: dict[str, dict[str, str]]) -> None:
    """Two real turns on one thread: the follow-up is answered about the order from the first turn."""
    authorization_header = f"Bearer {auth_tokens['customer']['token']}"
    thread_config = {"configurable": {"thread_id": str(uuid.uuid4())}}
    context = RunContext(authorization_header=authorization_header)

    async def ask(question: str) -> dict:
        state = build_initial_state(query=question, authorization_header=authorization_header, debug=False)
        return await chat_graph.ainvoke(build_turn_input(state), thread_config, context=context)

    first_turn = await ask("What is the status of order 1?")
    second_turn = await ask("How was it paid?")

    assert "delivered" in first_turn["answer"].lower()
    assert "order 1" in second_turn["query"].lower()
    assert "credit card" in second_turn["answer"].lower()
