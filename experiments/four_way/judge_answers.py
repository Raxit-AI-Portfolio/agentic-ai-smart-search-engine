"""Judge whether the answers of a variant run are correct.

Run as: python -m experiments.four_way.judge_answers RESULTS_FILE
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
from experiments.four_way.prompts import build_judge_messages
from experiments.four_way.run_variants import GOLDEN_PATH, QuestionScore, VariantRun
from experiments.four_way.variants import VariantName


class AnswerVerdict(BaseModel):
    """The judge's verdict on one answer."""

    is_correct: bool
    reason: str


class JudgedAnswer(BaseModel):
    """One answer with its verdict, kept so the owner can check the judge."""

    question_id: str
    variant: VariantName
    question: str
    gold_answer: str
    # Empty when the reply was not valid JSON.
    model_answer: str
    # None when the judge call failed.
    is_correct: bool | None
    reason: str


class CorrectnessSummary(BaseModel):
    """Answer correctness of one variant."""

    variant: VariantName
    judged_count: int
    correct_count: int
    correctness_rate: float | None
    judge_error_count: int


class JudgedRun(BaseModel):
    """The verdicts on one results file."""

    results_file: str
    model_name: str
    judge_model_name: str
    created_at: datetime
    summaries: list[CorrectnessSummary]
    judged_answers: list[JudgedAnswer]


async def judge_answer(golden_item: GoldenItem, question_score: QuestionScore, judge: BaseChatModel) -> JudgedAnswer:
    """Judge one answer to an answerable question."""
    parsed_answer = question_score.variant_answer.parsed_answer
    model_answer = "" if parsed_answer is None else parsed_answer.answer
    is_correct: bool | None = False

    if parsed_answer is None:
        reason = "not valid JSON"
    elif parsed_answer.abstain:
        reason = "abstained on an answerable question"
    else:
        try:
            grader = judge.with_structured_output(AnswerVerdict)
            messages = build_judge_messages(golden_item.question, golden_item.gold_answer, model_answer)
            verdict = AnswerVerdict.model_validate(await grader.ainvoke(messages))
            is_correct, reason = verdict.is_correct, verdict.reason
        except Exception as error:  # noqa: BLE001 - one failed judge call must not stop the run
            is_correct, reason = None, str(error)

    return JudgedAnswer(
        question_id=golden_item.id,
        variant=question_score.variant_answer.variant,
        question=golden_item.question,
        gold_answer=golden_item.gold_answer,
        model_answer=model_answer,
        is_correct=is_correct,
        reason=reason,
    )


def summarize_correctness(variant: VariantName, judged_answers: list[JudgedAnswer]) -> CorrectnessSummary:
    """Total the verdicts of one variant."""
    judged_count = sum(answer.is_correct is not None for answer in judged_answers)
    correct_count = sum(answer.is_correct is True for answer in judged_answers)
    return CorrectnessSummary(
        variant=variant,
        judged_count=judged_count,
        correct_count=correct_count,
        correctness_rate=correct_count / judged_count if judged_count else None,
        judge_error_count=len(judged_answers) - judged_count,
    )


async def judge_run(results_path: Path) -> JudgedRun:
    """Judge every answer to an answerable question in one results file."""
    variant_run = VariantRun.model_validate_json(results_path.read_text(encoding="utf-8"))
    golden_items_by_id = {golden_item.id: golden_item for golden_item in load_golden(GOLDEN_PATH)}
    judge = judge_model()

    judged_answers: list[JudgedAnswer] = []
    # One at a time, to stay within API rate limits.
    for question_score in variant_run.question_scores:
        golden_item = golden_items_by_id.get(question_score.question_id)
        if golden_item is None:
            raise SystemExit(f"golden.jsonl changed after the run: missing id {question_score.question_id}")
        # The abstain rates of the variant run already score the unanswerable questions.
        if golden_item.abstain:
            continue
        judged_answers.append(await judge_answer(golden_item, question_score, judge))

    summaries = [
        summarize_correctness(
            variant_summary.variant,
            [answer for answer in judged_answers if answer.variant == variant_summary.variant],
        )
        for variant_summary in variant_run.summaries
    ]
    return JudgedRun(
        results_file=results_path.name,
        model_name=variant_run.model_name,
        judge_model_name=settings.judge_model,
        created_at=datetime.now(),
        summaries=summaries,
        judged_answers=judged_answers,
    )


def main() -> None:
    """Read the results file name, judge it, and save and print the verdicts."""
    parser = argparse.ArgumentParser(description="Judge the answers of a variant run.")
    parser.add_argument("results_file", type=Path)
    results_file = parser.parse_args().results_file

    judged_run = asyncio.run(judge_run(results_file))
    judged_path = results_file.with_name(f"{results_file.stem}-judged.json")
    judged_path.write_text(judged_run.model_dump_json(indent=2), encoding="utf-8")

    for summary in judged_run.summaries:
        print(summary)
    print(judged_path)


if __name__ == "__main__":
    main()
