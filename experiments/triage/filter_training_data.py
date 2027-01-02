"""Filter the teacher's messages and write the training and validation files of variant D.

Run as: python -m experiments.triage.filter_training_data [--limit N]

The judge labels each message from the full rules without seeing the label from the code. A message is kept
only when all three fields agree. Verdicts are saved after every judge call, and a rerun judges only the
messages without a verdict. Delete the verdict file first when FULL_RULES_PROMPT changed.

A rejected message is kept when it is also listed in reviewed_accepted.jsonl: a review found that its text
matches the label of the rules and that the judge was wrong.
"""

import argparse
import asyncio
import random
from collections import Counter
from pathlib import Path

from langchain_core.callbacks import get_usage_metadata_callback
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from experiments.finetuning.check_overlap import find_overlaps
from experiments.finetuning.training_config import TrainingExample
from experiments.four_way.clients import judge_model
from experiments.triage.generate_training_data import (
    RAW_MESSAGES_PATH,
    TRAINING_DATA_DIR,
    RawMessage,
    read_raw_messages,
)
from experiments.triage.label_rules import RANDOM_SEED
from experiments.triage.prompts import build_base_triage_messages, build_full_rules_messages
from experiments.triage.run_triage import MESSAGES_PATH
from experiments.triage.schema import TriageDecision, TriageMessage, load_triage_messages

VERDICTS_PATH = TRAINING_DATA_DIR / "verdicts.jsonl"
OVERLAPS_PATH = TRAINING_DATA_DIR / "dropped_overlaps.jsonl"
REVIEWED_PATH = TRAINING_DATA_DIR / "reviewed_accepted.jsonl"
TRAIN_PATH = TRAINING_DATA_DIR / "train.jsonl"
VALIDATION_PATH = TRAINING_DATA_DIR / "validation.jsonl"
VALIDATION_COUNT = 50


class JudgedMessage(BaseModel):
    """One raw message with the judge's label, kept so the owner can check the judge."""

    raw_message: RawMessage
    judge_decision: TriageDecision
    is_accepted: bool


async def judge_message(raw_message: RawMessage, judge: BaseChatModel) -> JudgedMessage:
    """Let the judge label one message and compare it with the label of the rules."""
    # The judge sees only the text, never the scenario or the label from the code.
    messages = build_full_rules_messages(raw_message.message_text)
    judge_decision = TriageDecision.model_validate(
        await judge.with_structured_output(TriageDecision).ainvoke(messages)
    )
    return JudgedMessage(
        raw_message=raw_message,
        judge_decision=judge_decision,
        is_accepted=judge_decision == raw_message.expected_decision,
    )


async def judge_all(raw_messages: list[RawMessage], judge: BaseChatModel) -> list[JudgedMessage]:
    """Judge every message without a saved verdict and return the verdicts in the order of the messages."""
    saved_verdicts: dict[str, JudgedMessage] = {}
    if VERDICTS_PATH.exists():
        with VERDICTS_PATH.open(encoding="utf-8") as verdicts_file:
            for line in verdicts_file:
                if line.strip():
                    judged_message = JudgedMessage.model_validate_json(line)
                    saved_verdicts[judged_message.raw_message.scenario.scenario_id] = judged_message

    judged_messages: list[JudgedMessage] = []
    # One at a time, to stay within API rate limits.
    for raw_message in raw_messages:
        scenario_id = raw_message.scenario.scenario_id
        saved_verdict = saved_verdicts.get(scenario_id)
        # The ids stay the same when the teacher runs again, so an old verdict counts only for the same text.
        if saved_verdict is not None and saved_verdict.raw_message == raw_message:
            judged_messages.append(saved_verdict)
            continue
        try:
            judged_message = await judge_message(raw_message, judge)
        except Exception as error:  # noqa: BLE001 - one failed judge call must not stop the run
            print(f"Error judging message {scenario_id}: {error}")
            continue
        with VERDICTS_PATH.open("a", encoding="utf-8") as verdicts_file:
            verdicts_file.write(judged_message.model_dump_json() + "\n")
        judged_messages.append(judged_message)
    return judged_messages


def drop_overlaps(raw_messages: list[RawMessage], frozen_messages: list[TriageMessage]) -> list[RawMessage]:
    """Remove messages that are too close to a dev or test message."""
    overlap_hits = find_overlaps(
        [raw_message.message_text for raw_message in raw_messages],
        [frozen_message.message_text for frozen_message in frozen_messages],
    )
    with OVERLAPS_PATH.open("w", encoding="utf-8", newline="\n") as overlaps_file:
        for overlap_hit in overlap_hits:
            overlaps_file.write(overlap_hit.model_dump_json() + "\n")
    overlapping_texts = {overlap_hit.training_question for overlap_hit in overlap_hits}
    return [raw_message for raw_message in raw_messages if raw_message.message_text not in overlapping_texts]


def split_messages(raw_messages: list[RawMessage]) -> tuple[list[RawMessage], list[RawMessage]]:
    """Drop repeated texts, shuffle, and return the training part and the validation part."""
    seen_texts: set[str] = set()
    unique_messages: list[RawMessage] = []
    for raw_message in raw_messages:
        normalized_text = raw_message.message_text.strip().lower()
        if normalized_text not in seen_texts:
            seen_texts.add(normalized_text)
            unique_messages.append(raw_message)
    if len(unique_messages) <= VALIDATION_COUNT:
        raise ValueError(f"Not enough unique messages for validation: {len(unique_messages)} <= {VALIDATION_COUNT}")
    random.Random(RANDOM_SEED).shuffle(unique_messages)
    return unique_messages[VALIDATION_COUNT:], unique_messages[:VALIDATION_COUNT]


def build_training_example(raw_message: RawMessage) -> TrainingExample:
    """Turn an accepted message into the exact prompt and reply of variant D."""
    # D gets this same prompt when it runs. A difference between training and serving lowers quality silently.
    messages = build_base_triage_messages(raw_message.message_text)
    return TrainingExample(
        example_id=raw_message.scenario.scenario_id,
        system_prompt=messages[0][1],
        user_message=messages[1][1],
        expected_answer=raw_message.expected_decision.model_dump_json(),
    )


def write_training_examples(path: Path, raw_messages: list[RawMessage]) -> None:
    """Write the messages in the format that the training code reads."""
    # Fixed line ends, because the training run records the hash of the file.
    with path.open("w", encoding="utf-8", newline="\n") as training_file:
        for raw_message in raw_messages:
            training_file.write(build_training_example(raw_message).model_dump_json() + "\n")


async def filter_messages(limit: int | None) -> None:
    """Judge the raw messages and, on a full run, write the final files."""
    raw_messages = read_raw_messages(RAW_MESSAGES_PATH)[:limit]
    with get_usage_metadata_callback() as usage_callback:
        judged_messages = await judge_all(raw_messages, judge_model())

    # Whole messages are compared, so a review does not carry over to a new text under the same id.
    reviewed_messages = read_raw_messages(REVIEWED_PATH)
    accepted_messages = [
        judged.raw_message
        for judged in judged_messages
        if judged.is_accepted or judged.raw_message in reviewed_messages
    ]
    accepted_by_review = len(accepted_messages) - sum(judged.is_accepted for judged in judged_messages)
    judged_counts = Counter(judged.raw_message.scenario.group_name for judged in judged_messages)
    accepted_counts = Counter(raw_message.scenario.group_name for raw_message in accepted_messages)
    # Printed per group, so a group that the filter empties is visible.
    for group_name, judged_count in sorted(judged_counts.items()):
        accepted_count = accepted_counts[group_name]
        print(f"{group_name}: {accepted_count} accepted, {judged_count - accepted_count} rejected")
    print(f"Accepted by review: {accepted_by_review}")
    print(f"Token usage: {usage_callback.usage_metadata}")

    # A trial run must not write the final files.
    if limit is not None:
        return
    missing_count = len(raw_messages) - len(judged_messages)
    if missing_count:
        raise SystemExit(f"{missing_count} message(s) have no verdict. Run again to judge them.")

    remaining_messages = drop_overlaps(accepted_messages, load_triage_messages(MESSAGES_PATH))
    training_part, validation_part = split_messages(remaining_messages)
    write_training_examples(TRAIN_PATH, training_part)
    write_training_examples(VALIDATION_PATH, validation_part)

    print(f"Accepted: {len(accepted_messages)}")
    print(f"Dropped for overlap: {len(accepted_messages) - len(remaining_messages)}")
    print(f"Dropped as repeats: {len(remaining_messages) - len(training_part) - len(validation_part)}")
    print(f"Training: {len(training_part)}")
    print(f"Validation: {len(validation_part)}")


def main() -> None:
    """Read the arguments and filter the raw messages."""
    parser = argparse.ArgumentParser(
        description="Filter the teacher's messages and write the training and validation files of variant D."
    )
    parser.add_argument("--limit", type=int, default=None, help="judge only the first N raw messages")
    arguments = parser.parse_args()
    asyncio.run(filter_messages(arguments.limit))


if __name__ == "__main__":
    main()
