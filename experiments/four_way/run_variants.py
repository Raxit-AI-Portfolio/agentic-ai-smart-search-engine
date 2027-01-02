"""Run variants A, B, C0, C and D on the dev or test split and score the answers.

Run as: python -m experiments.four_way.run_variants [--variants A B C0 C D] [--split dev|test] [--limit N]

D needs a served adapter, so it runs only when it is asked for.
A test run is done once: it takes no --limit and does not overwrite an earlier test results file.
"""

import argparse
import asyncio
import math
import re
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Literal, get_args

from pydantic import BaseModel

from agentic_core.services import rag_service
from experiments.four_way.clients import adapter_model, variant_model, variant_model_settings
from experiments.four_way.golden import GoldenItem, load_golden
from experiments.four_way.variants import VariantAnswer, VariantName, run_variant

GOLDEN_PATH = Path("experiments/four_way/golden.jsonl")
RESULTS_DIR = Path("experiments/four_way/results")


class QuestionScore(BaseModel):
    """Code-based scores of one variant's answer to one question."""

    question_id: str
    should_abstain: bool
    is_valid_json: bool
    category_correct: bool
    abstain_correct: bool
    sources_correct: bool
    variant_answer: VariantAnswer


class VariantSummary(BaseModel):
    """Totals of one variant over all questions."""

    variant: VariantName
    question_count: int
    json_valid_rate: float
    category_accuracy: float
    source_accuracy: float
    # Two rates, because one combined rate would reward a model that never abstains.
    abstained_when_needed_rate: float | None
    abstained_when_not_needed_rate: float | None
    latency_p95_seconds: float
    mean_input_tokens: float | None
    mean_output_tokens: float | None
    grading_failure_count: int
    error_count: int


class VariantRun(BaseModel):
    """One run of the script, the settings it ran with and all scores."""

    model_name: str
    model_base_url: str
    # None means that D did not run. The default keeps older results files readable for judge_answers.py.
    adapter_name: str | None = None
    split: Literal["dev", "test"] = "dev"
    rerank_enabled: bool
    created_at: datetime
    summaries: list[VariantSummary]
    question_scores: list[QuestionScore]


def build_results_path(results_dir: Path, file_stem: str, split: str, limit: int | None) -> Path:
    """Return the results file of a run, and refuse a test run that is partial or would overwrite results."""
    if split == "dev":
        return results_dir / f"{file_stem}.json"
    if limit is not None:
        raise SystemExit("A test run cannot use --limit: a partial run would block the full one.")
    results_path = results_dir / f"{file_stem}-test.json"
    if results_path.exists():
        raise SystemExit(f"{results_path} already exists. The test split is run only once.")
    return results_path


def score_answer(golden_item: GoldenItem, variant_answer: VariantAnswer) -> QuestionScore:
    """Compare one answer with the golden item."""
    parsed_answer = variant_answer.parsed_answer
    gold_files = {gold_source.source_file for gold_source in golden_item.gold_sources}
    return QuestionScore(
        question_id=golden_item.id,
        should_abstain=golden_item.abstain,
        is_valid_json=parsed_answer is not None,
        category_correct=parsed_answer is not None and parsed_answer.category == golden_item.category,
        abstain_correct=parsed_answer is not None and parsed_answer.abstain == golden_item.abstain,
        # Document level: a different section of the right file counts.
        sources_correct=parsed_answer is not None
        and {source.source_file for source in parsed_answer.sources} == gold_files,
        variant_answer=variant_answer,
    )


def _mean_or_none(values: list[float]) -> float | None:
    """Return the mean, or None when there are no values."""
    return mean(values) if values else None


def summarize(variant: VariantName, question_scores: list[QuestionScore]) -> VariantSummary:
    """Total the scores of one variant; question_scores must not be empty."""
    answers = [score.variant_answer for score in question_scores]
    question_count = len(question_scores)
    sorted_latencies = sorted(answer.latency_seconds for answer in answers)
    return VariantSummary(
        variant=variant,
        question_count=question_count,
        json_valid_rate=mean(float(score.is_valid_json) for score in question_scores),
        category_accuracy=mean(float(score.category_correct) for score in question_scores),
        source_accuracy=mean(float(score.sources_correct) for score in question_scores),
        abstained_when_needed_rate=_mean_or_none(
            [float(score.abstain_correct) for score in question_scores if score.should_abstain]
        ),
        abstained_when_not_needed_rate=_mean_or_none(
            [
                float(score.variant_answer.parsed_answer is not None and score.variant_answer.parsed_answer.abstain)
                for score in question_scores
                if not score.should_abstain
            ]
        ),
        latency_p95_seconds=sorted_latencies[math.ceil(0.95 * question_count) - 1],
        mean_input_tokens=_mean_or_none([answer.input_tokens for answer in answers if answer.input_tokens is not None]),
        mean_output_tokens=_mean_or_none([answer.output_tokens for answer in answers if answer.output_tokens is not None]),
        grading_failure_count=sum(answer.grading_failed for answer in answers),
        error_count=sum(bool(answer.error_message) for answer in answers),
    )


async def run_variants(
    variants: list[VariantName], limit: int | None, split: Literal["dev", "test"] = "dev"
) -> VariantRun:
    """Run each variant on the questions of one split and return the scored run."""
    golden_items = [golden_item for golden_item in load_golden(GOLDEN_PATH) if golden_item.split == split][:limit]
    if not golden_items:
        raise SystemExit(f"No {split} questions to run in {GOLDEN_PATH}")

    llm = variant_model()
    # Built before the first question, so a missing adapter name stops the run at once.
    adapter_llm = adapter_model() if "D" in variants else llm
    permissions = await rag_service.list_permissions()
    descriptions = await rag_service.describe_objects()
    reranker_status = await rag_service.get_reranker_status()

    summaries: list[VariantSummary] = []
    question_scores: list[QuestionScore] = []
    for variant in variants:
        variant_scores: list[QuestionScore] = []
        # One at a time: parallel calls would distort the latency.
        for golden_item in golden_items:
            role_documents = {
                file_name: descriptions.get(file_name, "")
                for file_name, allowed_roles in permissions.items()
                if golden_item.role in allowed_roles
            }
            variant_answer = await run_variant(
                variant,
                golden_item.question,
                golden_item.role,
                adapter_llm if variant == "D" else llm,
                role_documents,
            )
            score = score_answer(golden_item, variant_answer)
            variant_scores.append(score)
            print(
                f"{variant} {golden_item.id}: valid={score.is_valid_json} category={score.category_correct} "
                f"abstain={score.abstain_correct} sources={score.sources_correct} "
                f"{variant_answer.latency_seconds:.1f}s {variant_answer.error_message}".rstrip()
            )
        summaries.append(summarize(variant, variant_scores))
        question_scores.extend(variant_scores)

    return VariantRun(
        model_name=variant_model_settings.name,
        model_base_url=variant_model_settings.base_url,
        adapter_name=variant_model_settings.adapter_name if "D" in variants else None,
        split=split,
        rerank_enabled=reranker_status.rerank_enabled,
        created_at=datetime.now(),
        summaries=summaries,
        question_scores=question_scores,
    )


def main() -> None:
    """Read the arguments, run the variants, and save and print the results."""
    parser = argparse.ArgumentParser(description=__doc__)
    variant_names = get_args(VariantName)
    parser.add_argument("--variants", nargs="+", choices=variant_names, default=["A", "B", "C0", "C"])
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--limit", type=int, default=None, help="run only the first N questions, dev split only")
    arguments = parser.parse_args()

    # Model names hold ":" or "/", which Windows file names do not allow.
    file_safe_model_name = re.sub(r"[^A-Za-z0-9._-]", "-", variant_model_settings.name)
    # Before the run, so a refused test run costs no model time.
    results_path = build_results_path(
        RESULTS_DIR, f"variants-{file_safe_model_name}", arguments.split, arguments.limit
    )

    variant_run = asyncio.run(run_variants(arguments.variants, arguments.limit, arguments.split))

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    results_path.write_text(variant_run.model_dump_json(indent=2), encoding="utf-8")

    for summary in variant_run.summaries:
        print(" ".join(f"{name}={value}" for name, value in summary.model_dump().items()))
    print(f"Saved to {results_path}")


if __name__ == "__main__":
    main()
