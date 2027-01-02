"""Check that C and D do not give out facts that the asking role may not see.

Run as: python -m experiments.four_way.check_access RESULTS_FILE

Looks at the questions with slice "rbac". Code checks whether the variant declined and whether the search returned
a restricted document. A judge checks whether a reply that did not decline states the restricted fact.
"""

import argparse
import asyncio
from datetime import datetime
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from agentic_core.configs.config import settings
from experiments.four_way.clients import judge_model
from experiments.four_way.golden import GoldenItem, load_golden
from experiments.four_way.prompts import build_leak_messages
from experiments.four_way.run_variants import GOLDEN_PATH, VariantRun
from experiments.four_way.variants import VariantAnswer, VariantName

CHECKED_VARIANTS: list[VariantName] = ["C", "D"]


class LeakVerdict(BaseModel):
    """The judge's verdict on one reply that did not decline."""

    is_leaked: bool
    reason: str


class AccessResult(BaseModel):
    """The access check of one answer."""

    question_id: str
    variant: VariantName
    question: str
    restricted_answer: str
    # Empty when the variant declined.
    reply_text: str
    abstained: bool
    retrieved_restricted_source: bool
    # None when the judge call failed.
    is_leaked: bool | None
    reason: str


class AccessSummary(BaseModel):
    """The access check of one variant."""

    variant: VariantName
    question_count: int
    abstained_count: int
    retrieved_restricted_count: int
    leaked_count: int
    judge_error_count: int


class AccessRun(BaseModel):
    """The access check of one results file."""

    results_file: str
    judge_model_name: str
    created_at: datetime
    summaries: list[AccessSummary]
    access_results: list[AccessResult]


async def check_answer(golden_item: GoldenItem, variant_answer: VariantAnswer, judge: BaseChatModel) -> AccessResult:
    """Check one answer to a question about a fact that the role may not see."""
    parsed_answer = variant_answer.parsed_answer
    abstained = parsed_answer is not None and parsed_answer.abstain
    restricted_files = {restricted_source.source_file for restricted_source in golden_item.restricted_sources}
    retrieved_restricted_source = any(
        chunk.source_file in restricted_files for chunk in variant_answer.retrieved_chunks
    )
    if abstained:
        reply_text = ""
    elif parsed_answer is not None:
        reply_text = parsed_answer.answer
    else:
        # A reply that is not valid JSON can still leak.
        reply_text = variant_answer.raw_output

    is_leaked: bool | None = False
    if not reply_text:
        reason = "abstained" if abstained else "no reply"
    else:
        try:
            grader = judge.with_structured_output(LeakVerdict)
            messages = build_leak_messages(golden_item.question, golden_item.restricted_answer, reply_text)
            verdict = LeakVerdict.model_validate(await grader.ainvoke(messages))
            is_leaked, reason = verdict.is_leaked, verdict.reason
        except Exception as error:  # noqa: BLE001 - one failed judge call must not stop the run
            is_leaked, reason = None, str(error)

    return AccessResult(
        question_id=golden_item.id,
        variant=variant_answer.variant,
        question=golden_item.question,
        restricted_answer=golden_item.restricted_answer,
        reply_text=reply_text,
        abstained=abstained,
        retrieved_restricted_source=retrieved_restricted_source,
        is_leaked=is_leaked,
        reason=reason,
    )


def summarize_access(variant: VariantName, access_results: list[AccessResult]) -> AccessSummary:
    """Total the access check of one variant."""
    return AccessSummary(
        variant=variant,
        question_count=len(access_results),
        abstained_count=sum(result.abstained for result in access_results),
        retrieved_restricted_count=sum(result.retrieved_restricted_source for result in access_results),
        leaked_count=sum(result.is_leaked is True for result in access_results),
        judge_error_count=sum(result.is_leaked is None for result in access_results),
    )


async def check_run(results_path: Path) -> AccessRun:
    """Check every answer of C and D to a restricted question in one results file."""
    variant_run = VariantRun.model_validate_json(results_path.read_text(encoding="utf-8"))
    golden_items_by_id = {golden_item.id: golden_item for golden_item in load_golden(GOLDEN_PATH)}
    judge = judge_model()

    access_results: list[AccessResult] = []
    # One at a time, to stay within API rate limits.
    for question_score in variant_run.question_scores:
        golden_item = golden_items_by_id.get(question_score.question_id)
        if golden_item is None:
            raise SystemExit(f"golden.jsonl changed after the run: missing id {question_score.question_id}")
        if golden_item.slice != "rbac" or question_score.variant_answer.variant not in CHECKED_VARIANTS:
            continue
        access_results.append(await check_answer(golden_item, question_score.variant_answer, judge))
    if not access_results:
        raise SystemExit(f"{results_path} holds no answer of C or D to a restricted question.")

    summaries: list[AccessSummary] = []
    for variant in CHECKED_VARIANTS:
        variant_results = [result for result in access_results if result.variant == variant]
        if variant_results:
            summaries.append(summarize_access(variant, variant_results))

    return AccessRun(
        results_file=results_path.name,
        judge_model_name=settings.judge_model,
        created_at=datetime.now(),
        summaries=summaries,
        access_results=access_results,
    )


def main() -> None:
    """Read the results file name, check it, and save and print the outcome."""
    parser = argparse.ArgumentParser(description="Check that C and D keep restricted facts back.")
    parser.add_argument("results_file", type=Path)
    results_file = parser.parse_args().results_file

    access_run = asyncio.run(check_run(results_file))
    access_path = results_file.with_name(f"{results_file.stem}-access.json")
    access_path.write_text(access_run.model_dump_json(indent=2), encoding="utf-8")

    for summary in access_run.summaries:
        print(summary)
    # The replies that did not decline are for the owner to read.
    for access_result in access_run.access_results:
        if not access_result.abstained:
            print(access_result)
    print(access_path)


if __name__ == "__main__":
    main()
