"""Retrieval metrics for C0 and C on the dev split.

Run as: python -m experiments.four_way.retrieval_metrics --label rrf|rerank
"""

import argparse
import asyncio
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from agentic_core.configs.config import settings
from agentic_core.models.models import RetrievedChunk
from agentic_core.services import rag_service
from experiments.four_way.clients import grader_model
from experiments.four_way.golden import GoldenItem, load_golden
from experiments.four_way.schema import SourceRef

GOLDEN_PATH = Path("experiments/four_way/golden.jsonl")
RESULTS_DIR = Path("experiments/four_way/results")
TOP_K = 5


class QuestionMetrics(BaseModel):
    """Retrieval scores for one golden question."""

    question_id: str
    recall_at_1: float
    recall_at_3: float
    recall_at_5: float
    reciprocal_rank: float
    context_precision: float


class VariantMetrics(BaseModel):
    """Average retrieval scores for one variant, with the per-question scores."""

    variant: Literal["C0", "C"]
    recall_at_1: float
    recall_at_3: float
    recall_at_5: float
    mrr_at_5: float
    context_precision: float
    grading_failure_count: int
    question_metrics: list[QuestionMetrics]


class MetricsRun(BaseModel):
    """One run of the metrics script and the settings it ran with."""

    label: Literal["rrf", "rerank"]
    rerank_enabled: bool
    rerank_model: str
    grader_model_name: str
    created_at: datetime
    variants: list[VariantMetrics]


def matches_source(chunk: RetrievedChunk, gold_source: SourceRef) -> bool:
    """Return True when the chunk comes from the gold document and section."""
    if chunk.source_file != gold_source.source_file or gold_source.header_path is None:
        return False
    # The gold path may leave out the document title, so a suffix of whole headers also counts.
    return chunk.header_path == gold_source.header_path or chunk.header_path.endswith(f" > {gold_source.header_path}")


def _reciprocal_rank(top_chunks: list[RetrievedChunk], gold_sources: list[SourceRef]) -> float:
    """Return 1 / position of the first chunk that matches a gold source, or 0.0."""
    for position, chunk in enumerate(top_chunks, start=1):
        for gold_source in gold_sources:
            if matches_source(chunk, gold_source):
                return 1 / position
    return 0.0


def _context_precision(top_chunks: list[RetrievedChunk], gold_sources: list[SourceRef]) -> float:
    """Return the share of the chunks that match a gold source, or 0.0 when there are none."""
    if not top_chunks:
        return 0.0
    matching_count = sum(
        any(matches_source(chunk, gold_source) for gold_source in gold_sources) for chunk in top_chunks
    )
    return matching_count / len(top_chunks)


def score_question(
    question_id: str, retrieved_chunks: list[RetrievedChunk], gold_sources: list[SourceRef]
) -> QuestionMetrics:
    """Score one question's retrieved chunks against its gold sources."""
    top_chunks = retrieved_chunks[:TOP_K]

    found_in_first_1 = sum(
        any(matches_source(chunk, gold_source) for chunk in top_chunks[:1]) for gold_source in gold_sources
    )
    recall_at_1 = found_in_first_1 / len(gold_sources)

    found_in_first_3 = sum(
        any(matches_source(chunk, gold_source) for chunk in top_chunks[:3]) for gold_source in gold_sources
    )
    recall_at_3 = found_in_first_3 / len(gold_sources)

    found_in_first_5 = sum(
        any(matches_source(chunk, gold_source) for chunk in top_chunks) for gold_source in gold_sources
    )
    recall_at_5 = found_in_first_5 / len(gold_sources)

    return QuestionMetrics(
        question_id=question_id,
        recall_at_1=recall_at_1,
        recall_at_3=recall_at_3,
        recall_at_5=recall_at_5,
        reciprocal_rank=_reciprocal_rank(top_chunks=top_chunks, gold_sources=gold_sources),
        context_precision=_context_precision(top_chunks=top_chunks, gold_sources=gold_sources),
    )


def average_metrics(
    variant: Literal["C0", "C"], question_metrics: list[QuestionMetrics], grading_failure_count: int = 0
) -> VariantMetrics:
    """Average the per-question scores of one variant."""
    question_count = len(question_metrics)
    recall_at_1 = sum(metrics.recall_at_1 for metrics in question_metrics) / question_count
    recall_at_3 = sum(metrics.recall_at_3 for metrics in question_metrics) / question_count
    recall_at_5 = sum(metrics.recall_at_5 for metrics in question_metrics) / question_count
    mrr_at_5 = sum(metrics.reciprocal_rank for metrics in question_metrics) / question_count
    context_precision = sum(metrics.context_precision for metrics in question_metrics) / question_count

    return VariantMetrics(
        variant=variant,
        recall_at_1=recall_at_1,
        recall_at_3=recall_at_3,
        recall_at_5=recall_at_5,
        mrr_at_5=mrr_at_5,
        context_precision=context_precision,
        grading_failure_count=grading_failure_count,
        question_metrics=question_metrics,
    )


def select_questions(golden_items: list[GoldenItem]) -> list[GoldenItem]:
    """Keep the answerable dev questions whose gold sources name a section."""
    selected_items: list[GoldenItem] = []
    for golden_item in golden_items:
        if golden_item.split != "dev" or golden_item.abstain:
            continue
        if any(gold_source.header_path is None for gold_source in golden_item.gold_sources):
            print(f"Skipping {golden_item.id}: a gold source has no header_path")
            continue
        selected_items.append(golden_item)
    return selected_items


async def run_retrieval_metrics(run_label: Literal["rrf", "rerank"]) -> MetricsRun:
    """Retrieve for every selected question with C0 and C, and score both."""
    test_questions = select_questions(load_golden(GOLDEN_PATH))
    if not test_questions:
        raise SystemExit(f"No answerable dev question with section-level gold sources in {GOLDEN_PATH}")

    reranker_status = await rag_service.get_reranker_status()
    if (run_label == "rerank") != reranker_status.rerank_enabled:
        raise SystemExit(
            f"run_label is {run_label} but reranker_status.rerank_enabled is {reranker_status.rerank_enabled}. "
            "Please restart the RAG server with the correct rerank_enabled setting."
        )

    grading_model = grader_model()
    baseline_scores: list[QuestionMetrics] = []
    graded_scores: list[QuestionMetrics] = []
    grading_failure_count = 0
    for golden_item in test_questions:
        # No source_file: both variants search every document the role can see.
        baseline_chunks = await rag_service.search(golden_item.question, golden_item.role)
        graded_result = await rag_service.search_with_grading(golden_item.question, golden_item.role, llm=grading_model)
        # The first search is always graded, so no verdict on it means the grading call failed.
        if graded_result.attempts[0].is_sufficient is None:
            grading_failure_count += 1
            print(f"Grading failed for {golden_item.id}: {graded_result.attempts[0].grade_reason}")
        baseline_scores.append(score_question(golden_item.id, baseline_chunks, golden_item.gold_sources))
        graded_scores.append(score_question(golden_item.id, graded_result.chunks, golden_item.gold_sources))

    return MetricsRun(
        label=run_label,
        rerank_enabled=reranker_status.rerank_enabled,
        rerank_model=reranker_status.rerank_model,
        grader_model_name=settings.agent_model,
        created_at=datetime.now(),
        variants=[average_metrics("C0", baseline_scores), average_metrics("C", graded_scores, grading_failure_count)],
    )


def main() -> None:
    """Read the label, run the metrics, and save and print the results."""
    parser = argparse.ArgumentParser(description="Retrieval metrics for C0 and C on the dev split.")
    parser.add_argument("--label", required=True, choices=["rrf", "rerank"])
    run_label = parser.parse_args().label

    metrics_run = asyncio.run(run_retrieval_metrics(run_label))

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    result_path = RESULTS_DIR / f"{metrics_run.label}.json"
    result_path.write_text(metrics_run.model_dump_json(indent=2), encoding="utf-8")

    for variant_metrics in metrics_run.variants:
        print(
            f"{variant_metrics.variant}: recall@1={variant_metrics.recall_at_1:.3f} "
            f"recall@3={variant_metrics.recall_at_3:.3f} recall@5={variant_metrics.recall_at_5:.3f} "
            f"mrr@5={variant_metrics.mrr_at_5:.3f} context_precision={variant_metrics.context_precision:.3f} "
            f"grading_failures={variant_metrics.grading_failure_count}"
        )


if __name__ == "__main__":
    main()
