"""Unit tests for the variant runner, with a fake model and a fake RAG server."""

from typing import cast

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage

from agentic_core.models.models import RetrievalGrade
from agentic_core.services import rag_service
from experiments.four_way.golden import GoldenItem
from experiments.four_way.run_variants import QuestionScore, score_answer, summarize
from experiments.four_way.schema import PolicyAnswer, SourceRef
from experiments.four_way.variants import VariantAnswer, VariantName, run_variant

CHUNK_TEXT = "Electronics can be returned within 15 days."
CHUNK_ROW = {"text": CHUNK_TEXT, "source_file": "refund_return_policy.md", "header_path": "2.2", "score": 0.5}
VALID_REPLY = (
    '{"category": "returns_refunds", "answer": "15 days.", '
    '"sources": [{"source_file": "refund_return_policy.md"}], "abstain": false}'
)
ROLE_DOCUMENTS = {"refund_return_policy.md": "Returns and refunds"}


class FakeGrader:
    """Returns or raises the prepared grade."""

    def __init__(self, grade: RetrievalGrade | Exception) -> None:
        """Keep the grade to return."""
        self.grade = grade

    async def ainvoke(self, messages: list[tuple[str, str]]) -> RetrievalGrade:
        """Return, or raise, the prepared grade."""
        if isinstance(self.grade, Exception):
            raise self.grade
        return self.grade


class FakeVariantModel:
    """Stands in for the base model: a fixed reply and a fixed grade."""

    def __init__(self, reply_text: str, grade: RetrievalGrade | Exception | None = None) -> None:
        """Keep the reply and grade, and record the messages of each call."""
        self.reply_text = reply_text
        self.grade = grade or RetrievalGrade(is_sufficient=True, reason="answers it")
        self.received_messages: list[list[tuple[str, str]]] = []

    def with_structured_output(self, schema: type) -> FakeGrader:
        """Return the fake grader."""
        return FakeGrader(self.grade)

    async def ainvoke(self, messages: list[tuple[str, str]]) -> AIMessage:
        """Record the messages and return the prepared reply."""
        self.received_messages.append(messages)
        return AIMessage(content=self.reply_text)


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


async def _run(variant: VariantName, model: FakeVariantModel) -> VariantAnswer:
    """Run one customer question through the variant with the fake model."""
    return await run_variant(variant, "How long?", "customer", cast(BaseChatModel, model), ROLE_DOCUMENTS)


def _answer(parsed_answer: PolicyAnswer | None, latency_seconds: float = 1.0, error_message: str = "") -> VariantAnswer:
    """Build a variant answer with only the fields the scoring reads."""
    return VariantAnswer(
        variant="C0",
        raw_output="",
        parsed_answer=parsed_answer,
        latency_seconds=latency_seconds,
        input_tokens=None,
        output_tokens=None,
        error_message=error_message,
    )


async def test_base_variant_parses_valid_json_without_search(search_calls: list[dict]) -> None:
    """Variant A returns a parsed answer and never searches."""
    variant_answer = await _run("A", FakeVariantModel(VALID_REPLY))

    assert variant_answer.parsed_answer is not None
    assert search_calls == []
    assert variant_answer.retrieved_chunks == []
    assert variant_answer.error_message == ""


async def test_invalid_json_is_recorded_not_repaired() -> None:
    """A fenced reply stays invalid."""
    fenced_reply = f"```json\n{VALID_REPLY}\n```"

    variant_answer = await _run("B", FakeVariantModel(fenced_reply))

    assert variant_answer.parsed_answer is None
    assert variant_answer.raw_output == fenced_reply


async def test_c0_searches_once_and_shows_chunks(search_calls: list[dict]) -> None:
    """Variant C0 puts the retrieved text in the prompt."""
    model = FakeVariantModel(VALID_REPLY)

    variant_answer = await _run("C0", model)

    assert len(search_calls) == 1
    assert CHUNK_TEXT in model.received_messages[0][1][1]
    assert len(variant_answer.retrieved_chunks) == 1


async def test_c_records_a_failed_grading(search_calls: list[dict]) -> None:
    """Variant C keeps the chunks and flags the failure."""
    variant_answer = await _run("C", FakeVariantModel(VALID_REPLY, grade=RuntimeError("grader down")))

    assert variant_answer.grading_failed is True
    assert variant_answer.retrieved_chunks != []
    assert variant_answer.parsed_answer is not None


def test_score_answer_compares_sources_by_document() -> None:
    """A different section of the right file counts."""
    golden_item = GoldenItem(
        id="item-1",
        question="How long?",
        role="customer",
        category="returns_refunds",
        gold_answer="15 days",
        gold_sources=[SourceRef(source_file="refund_return_policy.md", header_path="2.2")],
        abstain=False,
        slice="seen",
        split="dev",
    )
    right_file = PolicyAnswer(
        category="returns_refunds",
        answer="15 days",
        sources=[SourceRef(source_file="refund_return_policy.md")],
        abstain=False,
    )
    wrong_file = right_file.model_copy(update={"sources": [SourceRef(source_file="legal_policies.md")]})

    assert score_answer(golden_item, _answer(right_file)).sources_correct is True
    assert score_answer(golden_item, _answer(wrong_file)).sources_correct is False


def test_summarize_computes_rates() -> None:
    """Rates, p95 latency and counts are computed."""
    parsed_answer = PolicyAnswer(category="returns_refunds", answer="15 days", sources=[], abstain=False)
    answered = QuestionScore(
        question_id="item-1",
        should_abstain=False,
        is_valid_json=True,
        category_correct=True,
        abstain_correct=True,
        sources_correct=True,
        variant_answer=_answer(parsed_answer),
    )
    failed = QuestionScore(
        question_id="item-2",
        should_abstain=True,
        is_valid_json=False,
        category_correct=False,
        abstain_correct=False,
        sources_correct=False,
        variant_answer=_answer(None, latency_seconds=3.0, error_message="boom"),
    )

    summary = summarize("C0", [answered, failed])

    assert summary.json_valid_rate == 0.5
    assert summary.latency_p95_seconds == 3.0
    assert summary.error_count == 1
    assert summary.abstained_when_needed_rate == 0.0
    assert summary.abstained_when_not_needed_rate == 0.0
