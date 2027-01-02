"""Unit tests for conversation memory. No server and no model is called."""

import pytest
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from agentic_core.nodes import api_node, contextualize_node
from agentic_core.nodes.step_graph import build_step_graph
from agentic_core.state.models.plan_models import Branch, PlanStep, StepResult
from agentic_core.state.state import RunContext, State
from frontend.graph_runner import build_turn_input


def _thread_config(thread_id: str) -> RunnableConfig:
    """Return the run config that selects one conversation."""
    return {"configurable": {"thread_id": thread_id}}


def _question_state(question: str) -> State:
    """Return a new turn's state, with the question as its only message."""
    return State(query=question, role="customer", messages=[HumanMessage(question)])


async def test_first_question_is_not_rewritten(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without earlier messages the model is not called and the query is kept."""

    async def fail_if_called(question: str, earlier_messages: list[AnyMessage]) -> str:
        raise AssertionError("rewrite_question must not be called for a first question")

    monkeypatch.setattr(contextualize_node, "rewrite_question", fail_if_called)

    update = await contextualize_node.contextualize_node(_question_state("q"))

    assert "query" not in update


async def test_follow_up_is_rewritten_from_recent_messages(monkeypatch: pytest.MonkeyPatch) -> None:
    """A follow-up gets the rewritten query, built from the last 6 earlier messages only."""
    received_messages: list[AnyMessage] = []

    async def fake_rewrite(question: str, earlier_messages: list[AnyMessage]) -> str:
        received_messages.extend(earlier_messages)
        return "standalone"

    monkeypatch.setattr(contextualize_node, "rewrite_question", fake_rewrite)
    earlier_messages: list[AnyMessage] = []
    for turn in range(4):
        earlier_messages += [HumanMessage(f"question {turn}"), AIMessage(f"answer {turn}")]
    state = State(query="q", role="customer", messages=[*earlier_messages, HumanMessage("q")])

    update = await contextualize_node.contextualize_node(state)

    assert update["query"] == "standalone"
    assert [message.content for message in received_messages] == [message.content for message in earlier_messages[-6:]]


async def test_second_turn_keeps_messages_and_resets_results() -> None:
    """Messages carry over to the next turn; trace, results, branches and answer do not."""
    states_at_turn_start: list[State] = []

    async def answer_question(state: State) -> dict:
        states_at_turn_start.append(state)
        step_result = StepResult(
            step_id="s1", branch_id="b1", approach_rank=1, source="api", resource="r", description="d"
        )
        return {
            "trace": ["ran"],
            "answer": "a",
            "messages": [AIMessage("a")],
            "step_results": {"b1.1.s1": step_result},
            "branches": {"b1": Branch(branch_id="b1", sub_query="q", approaches=[])},
        }

    builder = StateGraph(State)
    builder.add_node("answer_question", answer_question)
    builder.add_edge(START, "answer_question")
    builder.add_edge("answer_question", END)
    memory_graph = builder.compile(checkpointer=InMemorySaver())

    await memory_graph.ainvoke(build_turn_input(_question_state("first")), _thread_config("one"))
    second_turn = await memory_graph.ainvoke(build_turn_input(_question_state("second")), _thread_config("one"))
    other_thread = await memory_graph.ainvoke(build_turn_input(_question_state("other")), _thread_config("two"))

    assert [message.content for message in second_turn["messages"]] == ["first", "a", "second", "a"]
    assert second_turn["trace"] == ["ran"]
    second_turn_start = states_at_turn_start[1]
    assert second_turn_start.step_results == {}
    assert second_turn_start.branches == {}
    assert second_turn_start.answer == ""
    assert len(other_thread["messages"]) == 2


async def test_nested_api_step_gets_the_token_from_the_run_context(monkeypatch: pytest.MonkeyPatch) -> None:
    """The token passed as context to the outer graph reaches api_node, and is not saved in a checkpoint."""
    received_tokens: list[str] = []

    async def fake_call_api(
        service: str, method: str, path: str, authorization_header: str, **request_values: dict | None
    ) -> dict:
        received_tokens.append(authorization_header)
        return {}

    monkeypatch.setattr(api_node.api_service, "call_api", fake_call_api)
    step = PlanStep(step_id="s1", description="d", source="api", resource="customer:GET /users")

    async def run_step(state: State, config: RunnableConfig) -> dict:
        result = await build_step_graph([step]).ainvoke(state, config)
        return {"step_results": result["step_results"]}

    builder = StateGraph(State, context_schema=RunContext)
    builder.add_node("run_step", run_step)
    builder.add_edge(START, "run_step")
    builder.add_edge("run_step", END)
    checkpointer = InMemorySaver()
    outer_graph = builder.compile(checkpointer=checkpointer)
    config = _thread_config("one")

    await outer_graph.ainvoke(_question_state("q"), config, context=RunContext(authorization_header="Bearer t"))

    assert received_tokens == ["Bearer t"]
    checkpoints = list(checkpointer.list(config))
    assert checkpoints
    assert "Bearer t" not in str(checkpoints)
