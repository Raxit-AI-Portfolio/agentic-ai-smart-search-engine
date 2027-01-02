"""Let the teacher model write the training messages of variant D and save its raw output.

Run as: python -m experiments.triage.generate_training_data [--limit N]

Messages are saved after every teacher call, and a rerun skips the scenarios that are already saved.
Delete the raw file first when the scenarios or the teacher prompt changed.
"""

import argparse
import asyncio
from pathlib import Path

from langchain_core.callbacks import get_usage_metadata_callback
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from experiments.four_way.clients import teacher_model
from experiments.triage.label_rules import Scenario, build_scenarios, compute_decision
from experiments.triage.schema import TriageDecision
from experiments.triage.teacher_prompts import build_teacher_messages

TRAINING_DATA_DIR = Path("experiments/triage/training_data")
RAW_MESSAGES_PATH = TRAINING_DATA_DIR / "raw_messages.jsonl"
SCENARIOS_PER_CALL = 10


class WrittenMessage(BaseModel):
    """One message written by the teacher."""

    scenario_id: str
    message_text: str


class TeacherReply(BaseModel):
    """The structured reply of one teacher call."""

    messages: list[WrittenMessage]


class RawMessage(BaseModel):
    """One unfiltered training message with its scenario and the label that the rules give it."""

    scenario: Scenario
    message_text: str
    expected_decision: TriageDecision


def read_raw_messages(path: Path) -> list[RawMessage]:
    """Read the raw messages saved so far; a missing file gives an empty list."""
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [RawMessage.model_validate_json(line) for line in lines if line.strip()]


def append_raw_messages(path: Path, raw_messages: list[RawMessage]) -> None:
    """Add messages to the raw file, so a later failure loses no paid output."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as raw_file:
        for raw_message in raw_messages:
            raw_file.write(raw_message.model_dump_json() + "\n")


async def write_messages(scenarios: list[Scenario], teacher: BaseChatModel) -> list[RawMessage]:
    """Ask the teacher for one message per scenario and attach the label of the rules."""
    structured_teacher = teacher.with_structured_output(TeacherReply)
    reply = TeacherReply.model_validate(await structured_teacher.ainvoke(build_teacher_messages(scenarios)))

    scenarios_by_id = {scenario.scenario_id: scenario for scenario in scenarios}
    raw_messages: list[RawMessage] = []
    for written_message in reply.messages:
        message_text = written_message.message_text.strip()
        if not message_text:
            continue
        # Popping skips unknown and repeated ids. A skipped scenario is written on the next run.
        scenario = scenarios_by_id.pop(written_message.scenario_id, None)
        if scenario is None:
            continue
        raw_messages.append(
            RawMessage(
                scenario=scenario,
                message_text=message_text,
                expected_decision=compute_decision(scenario.topic, set(scenario.signals), scenario.refund_amount),
            )
        )
    return raw_messages


async def generate(limit: int | None) -> None:
    """Run all teacher calls for the scenarios that have no message yet."""
    saved_ids = {raw_message.scenario.scenario_id for raw_message in read_raw_messages(RAW_MESSAGES_PATH)}
    pending_scenarios = [scenario for scenario in build_scenarios() if scenario.scenario_id not in saved_ids]
    batches = [
        pending_scenarios[start : start + SCENARIOS_PER_CALL]
        for start in range(0, len(pending_scenarios), SCENARIOS_PER_CALL)
    ][:limit]

    teacher = teacher_model()
    saved_count = 0
    failed_call_count = 0
    with get_usage_metadata_callback() as usage_callback:
        for batch_number, batch in enumerate(batches, start=1):
            try:
                raw_messages = await write_messages(batch, teacher)
            except Exception as error:  # noqa: BLE001 - one failed teacher call must not stop the run
                print(f"Error in teacher call {batch_number}: {error}")
                failed_call_count += 1
                continue
            append_raw_messages(RAW_MESSAGES_PATH, raw_messages)
            saved_count += len(raw_messages)
            print(f"Teacher call {batch_number} of {len(batches)}: {len(raw_messages)} message(s) saved")

    print(f"Saved messages: {saved_count}")
    print(f"Scenarios still without a message: {len(pending_scenarios) - saved_count}")
    print(f"Failed calls: {failed_call_count}")
    print(f"Token usage: {usage_callback.usage_metadata}")


def main() -> None:
    """Read the arguments and run the teacher."""
    parser = argparse.ArgumentParser(description="Write the training messages of variant D with the teacher model.")
    parser.add_argument("--limit", type=int, default=None, help="run only the first N teacher calls")
    arguments = parser.parse_args()
    asyncio.run(generate(arguments.limit))


if __name__ == "__main__":
    main()
