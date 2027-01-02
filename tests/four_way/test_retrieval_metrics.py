"""Unit tests for the retrieval metric calculations."""

from typing import Literal

import pytest

from agentic_core.models.models import GradedSearchResult, RerankerStatus, RetrievalAttempt, RetrievedChunk
from experiments.four_way import retrieval_metrics
from experiments.four_way.golden import GoldenItem
from experiments.four_way.retrieval_metrics import (
    QuestionMetrics,
    average_metrics,
    matches_source,
    score_question,
    select_questions,
)
from experiments.four_way.schema import SourceRef

POLICY_FILE = "refund_return_policy.md"


def make_chunk(header_path: str, source_file: str = POLICY_FILE) -> RetrievedChunk:
    """Build a retrieved chunk for one section."""
    return RetrievedChunk(text="chunk text", source_file=source_file, header_path=header_path, score=1.0)


def make_golden_item(
    question_id: str,
    split: Literal["dev", "test"] = "dev",
    abstain: bool = False,
    header_path: str | None = "1. Purpose",
) -> GoldenItem:
    """Build a golden question; an abstain item has no answer and no sources."""
    gold_sources = [] if abstain else [SourceRef(source_file=POLICY_FILE, header_path=header_path)]
    return GoldenItem(
        id=question_id,
        question="What is the purpose of the policy?",
        role="customer",
        category="returns_refunds",
        gold_answer="" if abstain else "It explains returns.",
        gold_sources=gold_sources,
        abstain=abstain,
        slice="seen",
        split=split,
    )


def fake_server_with_reranking_off(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the golden set, the grader model and the server's reranker status."""

    async def fake_get_reranker_status() -> RerankerStatus:
        """Report a server that runs without the reranker."""
        return RerankerStatus(rerank_enabled=False, rerank_model="fake-reranker")

    monkeypatch.setattr(retrieval_metrics, "load_golden", lambda path: [make_golden_item("q1")])
    monkeypatch.setattr(retrieval_metrics, "grader_model", lambda: None)
    monkeypatch.setattr(retrieval_metrics.rag_service, "get_reranker_status", fake_get_reranker_status)


def test_header_path_matches_full_or_trailing_heading() -> None:
    """A gold section matches by full path or last heading."""
    chunk = make_chunk("Refund Policy > 1. Purpose")

    assert matches_source(chunk, SourceRef(source_file=POLICY_FILE, header_path="Refund Policy > 1. Purpose"))
    assert matches_source(chunk, SourceRef(source_file=POLICY_FILE, header_path="1. Purpose"))
    assert not matches_source(chunk, SourceRef(source_file="financial_policies.md", header_path="1. Purpose"))
    assert not matches_source(chunk, SourceRef(source_file=POLICY_FILE, header_path="2. Scope"))
    assert not matches_source(
        make_chunk("Refund Policy > 11. Purpose"), SourceRef(source_file=POLICY_FILE, header_path="1. Purpose")
    )


def test_score_question_with_match_at_second_position() -> None:
    """A match in second place counts from recall@3 on."""
    retrieved_chunks = [make_chunk("Refund Policy > 2. Scope"), make_chunk("Refund Policy > 1. Purpose")]
    gold_sources = [SourceRef(source_file=POLICY_FILE, header_path="1. Purpose")]

    metrics = score_question("q1", retrieved_chunks, gold_sources)

    assert metrics.recall_at_1 == 0.0
    assert metrics.recall_at_3 == 1.0
    assert metrics.recall_at_5 == 1.0
    assert metrics.reciprocal_rank == 0.5
    assert metrics.context_precision == 0.5


def test_two_gold_sources_give_partial_recall() -> None:
    """Finding one of two gold sources gives half recall."""
    gold_sources = [
        SourceRef(source_file=POLICY_FILE, header_path="1. Purpose"),
        SourceRef(source_file=POLICY_FILE, header_path="2. Scope"),
    ]

    metrics = score_question("q1", [make_chunk("Refund Policy > 1. Purpose")], gold_sources)

    assert metrics.recall_at_5 == 0.5


def test_no_chunks_scores_zero() -> None:
    """A search that returns nothing scores zero."""
    metrics = score_question("q1", [], [SourceRef(source_file=POLICY_FILE, header_path="1. Purpose")])

    assert metrics.recall_at_1 == 0.0
    assert metrics.recall_at_3 == 0.0
    assert metrics.recall_at_5 == 0.0
    assert metrics.reciprocal_rank == 0.0
    assert metrics.context_precision == 0.0


def test_average_metrics() -> None:
    """Variant scores are the mean of the question scores."""
    question_metrics = [
        QuestionMetrics(
            question_id=question_id,
            recall_at_1=value,
            recall_at_3=value,
            recall_at_5=value,
            reciprocal_rank=value,
            context_precision=value,
        )
        for question_id, value in (("q1", 1.0), ("q2", 0.0))
    ]

    result = average_metrics("C0", question_metrics)

    assert result.variant == "C0"
    assert result.recall_at_1 == 0.5
    assert result.recall_at_3 == 0.5
    assert result.recall_at_5 == 0.5
    assert result.mrr_at_5 == 0.5
    assert result.context_precision == 0.5


def test_select_questions_keeps_answerable_dev_items_with_header_path() -> None:
    """Only answerable dev questions with a section are measured."""
    golden_items = [
        make_golden_item("dev_with_section"),
        make_golden_item("test_with_section", split="test"),
        make_golden_item("dev_abstain", abstain=True),
        make_golden_item("dev_without_section", header_path=None),
    ]

    assert [golden_item.id for golden_item in select_questions(golden_items)] == ["dev_with_section"]


async def test_failed_grading_is_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    """A question whose grading call failed is counted for variant C only."""
    chunks = [make_chunk("Refund Policy > 1. Purpose")]

    async def fake_search(query: str, role: str) -> list[RetrievedChunk]:
        """Return the fixed chunks."""
        return chunks

    async def fake_search_with_grading(query: str, role: str, *, llm: object) -> GradedSearchResult:
        """Return a result whose only attempt has no verdict."""
        attempt = RetrievalAttempt(search_query=query, chunk_count=1, grade_reason="proxy down")
        return GradedSearchResult(chunks=chunks, attempts=[attempt])

    fake_server_with_reranking_off(monkeypatch)
    monkeypatch.setattr(retrieval_metrics.rag_service, "search", fake_search)
    monkeypatch.setattr(retrieval_metrics.rag_service, "search_with_grading", fake_search_with_grading)

    metrics_run = await retrieval_metrics.run_retrieval_metrics("rrf")

    assert [variant.grading_failure_count for variant in metrics_run.variants] == [0, 1]


async def test_label_that_does_not_match_the_server_stops_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """A rerank label against a server with reranking off stops before any search."""

    async def fail_on_search(query: str, role: str) -> list[RetrievedChunk]:
        """Fail the test if any search runs."""
        raise AssertionError("no search may run when the label does not match")

    fake_server_with_reranking_off(monkeypatch)
    monkeypatch.setattr(retrieval_metrics.rag_service, "search", fail_on_search)

    with pytest.raises(SystemExit):
        await retrieval_metrics.run_retrieval_metrics("rerank")
