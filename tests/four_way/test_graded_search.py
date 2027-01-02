"""Unit tests for graded retrieval, with a fake model and a fake RAG server."""

from typing import cast

import pytest
from langchain_core.language_models import BaseChatModel

from agentic_core.models.models import RetrievalGrade
from agentic_core.services import rag_service

CHUNK_ROW = {"text": "Refunds take 5 days.", "source_file": "policy.md", "header_path": "Refunds", "score": 0.9}


class FakeGraderModel:
    """Stands in for the chat model and returns the prepared grades in order."""

    def __init__(self, replies: list[RetrievalGrade | Exception]) -> None:
        """Keep the replies to return and record the messages of each call."""
        self.replies = list(replies)
        self.received_messages: list[list[tuple[str, str]]] = []

    def with_structured_output(self, schema: type) -> "FakeGraderModel":
        """Return itself, as the replies are already typed."""
        return self

    async def ainvoke(self, messages: list[tuple[str, str]]) -> RetrievalGrade:
        """Record the messages and return, or raise, the next reply."""
        self.received_messages.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def search_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Replace the MCP call with a fake and return the arguments of each search."""
    recorded_arguments: list[dict] = []

    async def fake_call_tool(server: str, tool: str, arguments: dict) -> list[dict]:
        """Record the search arguments and return one chunk."""
        recorded_arguments.append(arguments)
        return [CHUNK_ROW]

    monkeypatch.setattr(rag_service, "call_tool", fake_call_tool)
    return recorded_arguments


async def test_sufficient_chunks_search_once(search_calls: list[dict]) -> None:
    """A passing grade ends retrieval after the first search."""
    grader_model = FakeGraderModel([RetrievalGrade(is_sufficient=True, reason="answers it")])

    result = await rag_service.search_with_grading(
        "refund time", "customer", llm=cast(BaseChatModel, grader_model)
    )

    assert len(search_calls) == 1
    assert len(grader_model.received_messages) == 1
    assert result.attempts[0].is_sufficient is True


async def test_weak_chunks_search_again_with_rewritten_query(search_calls: list[dict]) -> None:
    """A failing grade triggers one more search with the same role and document."""
    grader_model = FakeGraderModel(
        [RetrievalGrade(is_sufficient=False, reason="off topic", rewritten_query="refund processing days")]
    )

    result = await rag_service.search_with_grading(
        "refund time", "customer", "policy.md", llm=cast(BaseChatModel, grader_model)
    )

    assert [arguments["query"] for arguments in search_calls] == ["refund time", "refund processing days"]
    assert all(arguments["role"] == "customer" for arguments in search_calls)
    assert all(arguments["source_file"] == "policy.md" for arguments in search_calls)
    assert len(grader_model.received_messages) == 1
    assert result.attempts[1].is_sufficient is None


async def test_zero_rewrites_skips_grading(search_calls: list[dict]) -> None:
    """With no retry allowed, the model is not called."""
    grader_model = FakeGraderModel([])

    await rag_service.search_with_grading(
        "refund time", "customer", llm=cast(BaseChatModel, grader_model), max_rewrites=0
    )

    assert len(search_calls) == 1
    assert grader_model.received_messages == []


async def test_grader_failure_keeps_first_chunks(search_calls: list[dict]) -> None:
    """A failing grading call returns the chunks already retrieved."""
    grader_model = FakeGraderModel([ValueError("bad grader output")])

    result = await rag_service.search_with_grading(
        "refund time", "customer", llm=cast(BaseChatModel, grader_model)
    )

    assert len(search_calls) == 1
    assert [chunk.text for chunk in result.chunks] == [CHUNK_ROW["text"]]
    assert "bad grader output" in result.attempts[0].grade_reason
