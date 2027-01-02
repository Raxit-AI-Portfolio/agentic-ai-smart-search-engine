"""Filter the teacher's questions and write the training and validation files of variant D.

Run as: python -m experiments.four_way.filter_training_data [--limit N]

Verdicts are saved after every judge call, and a rerun judges only the examples without a verdict.
Delete the verdict file first when the judge prompts changed.
"""

import argparse
import asyncio
import random
from collections import Counter
from pathlib import Path

from langchain_core.callbacks import get_usage_metadata_callback
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from agentic_core.models.constants import ROLE_PERMISSIONS_DELTA
from experiments.finetuning.check_overlap import find_overlaps
from experiments.finetuning.training_config import TrainingExample
from experiments.four_way.clients import judge_model
from experiments.four_way.generate_training_data import (
    DOCUMENTS_DIR,
    RANDOM_SEED,
    RAW_EXAMPLES_PATH,
    TRAINING_DATA_DIR,
    RawExample,
    read_raw_examples,
)
from experiments.four_way.golden import GoldenItem, Role, load_golden
from experiments.four_way.prompts import build_abstain_messages, build_base_messages, build_support_messages
from experiments.four_way.run_variants import GOLDEN_PATH
from experiments.four_way.schema import PolicyAnswer, SourceRef

VERDICTS_PATH = TRAINING_DATA_DIR / "verdicts.jsonl"
OVERLAPS_PATH = TRAINING_DATA_DIR / "dropped_overlaps.jsonl"
TRAIN_PATH = TRAINING_DATA_DIR / "train.jsonl"
VALIDATION_PATH = TRAINING_DATA_DIR / "validation.jsonl"
VALIDATION_COUNT = 50


class FilterVerdict(BaseModel):
    """The judge's decision on one raw example."""

    is_acceptable: bool
    reason: str


class JudgedExample(BaseModel):
    """One raw example with its verdict, kept so the owner can check the judge."""

    raw_example: RawExample
    verdict: FilterVerdict


def load_visible_documents(role: Role) -> str:
    """Return the full text of every document the role can see, including the held-out one."""
    # The held-out document is included on purpose: without it, D would learn to abstain on questions that this
    # document answers. Its text reaches only the judge, never the training files.
    return "\n\n".join(
        (DOCUMENTS_DIR / f"{document_name}.md").read_text(encoding="utf-8")
        for document_name in sorted(ROLE_PERMISSIONS_DELTA[role]["rag"])
    )


async def judge_example(raw_example: RawExample, judge: BaseChatModel) -> JudgedExample:
    """Check that an answer is supported, or that a question to abstain on really has no visible answer."""
    if raw_example.kind == "answerable":
        messages = build_support_messages(
            raw_example.question,
            raw_example.answer,
            raw_example.category,
            raw_example.chunk_text,
        )
    else:
        messages = build_abstain_messages(
            raw_example.question,
            load_visible_documents(raw_example.role),
        )
    verdict = FilterVerdict.model_validate(await judge.with_structured_output(FilterVerdict).ainvoke(messages))
    return JudgedExample(raw_example=raw_example, verdict=verdict)


def build_training_example(raw_example: RawExample) -> TrainingExample:
    """Turn an accepted example into the exact prompt and reply of variant D."""
    policy_answer = PolicyAnswer(
        category=raw_example.category,
        answer=raw_example.answer,
        sources=[] if raw_example.source_file is None else [SourceRef(source_file=raw_example.source_file)],
        abstain=raw_example.source_file is None,
    )
    # D gets this same prompt when it runs. A difference between training and serving lowers quality silently.
    messages = build_base_messages(raw_example.question, raw_example.role)
    return TrainingExample(
        example_id=raw_example.example_id,
        system_prompt=messages[0][1],
        user_message=messages[1][1],
        expected_answer=policy_answer.model_dump_json(exclude_none=True),
    )


def drop_overlaps(raw_examples: list[RawExample], golden_items: list[GoldenItem]) -> list[RawExample]:
    """Remove examples whose question is too close to a dev or test question."""
    # The teacher saw the train seeds, so closeness to them is expected.
    test_questions = [golden_item.question for golden_item in golden_items if golden_item.split in ("dev", "test")]
    overlap_hits = find_overlaps([raw_example.question for raw_example in raw_examples], test_questions)
    with OVERLAPS_PATH.open("w", encoding="utf-8", newline="\n") as overlaps_file:
        for overlap_hit in overlap_hits:
            overlaps_file.write(overlap_hit.model_dump_json() + "\n")
    overlapping_questions = {overlap_hit.training_question for overlap_hit in overlap_hits}
    return [raw_example for raw_example in raw_examples if raw_example.question not in overlapping_questions]


def split_examples(raw_examples: list[RawExample]) -> tuple[list[RawExample], list[RawExample]]:
    """Shuffle the examples and return the training part and the validation part."""
    seen_questions: set[tuple[str, Role]] = set()
    unique_examples: list[RawExample] = []
    for raw_example in raw_examples:
        question_and_role = (raw_example.question.strip().lower(), raw_example.role)
        if question_and_role not in seen_questions:
            seen_questions.add(question_and_role)
            unique_examples.append(raw_example)
    if len(unique_examples) <= VALIDATION_COUNT:
        raise ValueError(f"Not enough unique examples for validation: {len(unique_examples)} <= {VALIDATION_COUNT}")
    random.Random(RANDOM_SEED).shuffle(unique_examples)
    return unique_examples[VALIDATION_COUNT:], unique_examples[:VALIDATION_COUNT]


async def judge_all(raw_examples: list[RawExample], judge: BaseChatModel) -> list[JudgedExample]:
    """Judge every example without a saved verdict and return the verdicts in the order of the examples."""
    saved_verdicts: dict[str, JudgedExample] = {}
    if VERDICTS_PATH.exists():
        with VERDICTS_PATH.open(encoding="utf-8") as verdicts_file:
            for line in verdicts_file:
                if line.strip():
                    judged_example = JudgedExample.model_validate_json(line)
                    saved_verdicts[judged_example.raw_example.example_id] = judged_example

    judged_examples: list[JudgedExample] = []
    # One at a time, to stay within API rate limits.
    for raw_example in raw_examples:
        saved_verdict = saved_verdicts.get(raw_example.example_id)
        # The teacher reuses the ids when it runs again, so an old verdict counts only for the same text.
        if saved_verdict is not None and saved_verdict.raw_example == raw_example:
            judged_examples.append(saved_verdict)
            continue
        try:
            judged_example = await judge_example(raw_example, judge)
        except Exception as error:  # noqa: BLE001 - one failed judge call must not stop the run
            print(f"Error judging example {raw_example.example_id}: {error}")
            continue
        with VERDICTS_PATH.open("a", encoding="utf-8") as verdicts_file:
            verdicts_file.write(judged_example.model_dump_json() + "\n")
        judged_examples.append(judged_example)
    return judged_examples


def write_training_examples(path: Path, raw_examples: list[RawExample]) -> None:
    """Write the examples in the format that the training code reads."""
    # Fixed line ends, because the training run records the hash of the file.
    with path.open("w", encoding="utf-8", newline="\n") as training_file:
        for raw_example in raw_examples:
            training_file.write(build_training_example(raw_example).model_dump_json() + "\n")


async def filter_examples(limit: int | None) -> None:
    """Judge the raw examples and, on a full run, write the final files."""
    raw_examples = read_raw_examples(RAW_EXAMPLES_PATH)[:limit]
    with get_usage_metadata_callback() as usage_callback:
        judged_examples = await judge_all(raw_examples, judge_model())

    accepted_examples = [
        judged_example.raw_example for judged_example in judged_examples if judged_example.verdict.is_acceptable
    ]
    judged_counts = Counter(judged_example.raw_example.kind for judged_example in judged_examples)
    accepted_counts = Counter(raw_example.kind for raw_example in accepted_examples)
    for kind, judged_count in judged_counts.items():
        print(f"{kind}: {accepted_counts[kind]} accepted, {judged_count - accepted_counts[kind]} rejected")
    print(f"Token usage: {usage_callback.usage_metadata}")

    # A trial run must not write the final files.
    if limit is not None:
        return
    missing_count = len(raw_examples) - len(judged_examples)
    if missing_count:
        raise SystemExit(f"{missing_count} example(s) have no verdict. Run again to judge them.")

    remaining_examples = drop_overlaps(accepted_examples, load_golden(GOLDEN_PATH))
    training_part, validation_part = split_examples(remaining_examples)
    write_training_examples(TRAIN_PATH, training_part)
    write_training_examples(VALIDATION_PATH, validation_part)

    print(f"Accepted: {len(accepted_examples)}")
    print(f"Dropped for overlap: {len(accepted_examples) - len(remaining_examples)}")
    print(f"Dropped as repeats: {len(remaining_examples) - len(training_part) - len(validation_part)}")
    print(f"Training: {len(training_part)}")
    print(f"Validation: {len(validation_part)}")


def main() -> None:
    """Read the arguments and filter the raw examples."""
    parser = argparse.ArgumentParser(
        description="Filter the teacher's questions and write the training and validation files of variant D."
    )
    parser.add_argument("--limit", type=int, default=None, help="judge only the first N raw examples")
    arguments = parser.parse_args()
    asyncio.run(filter_examples(arguments.limit))


if __name__ == "__main__":
    main()
