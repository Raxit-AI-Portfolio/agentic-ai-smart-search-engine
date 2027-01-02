"""Run the ticket triage variants on the dev or test messages and score the decisions.

Run as: python -m experiments.triage.run_triage [--variants A B C0 D] [--split dev|test] [--limit N]

A: short prompt. B: full rules. C0: full rules plus a search in the support SOP.
D: fine-tuned model with A's prompt. It needs a served adapter, so it runs only when it is asked for.
Needs the RAG server for C0, and the model server that VARIANT_MODEL_BASE_URL points at.
A test run is done once: it takes no --limit and does not overwrite an earlier test results file.
"""

import argparse
import asyncio
import math
import re
import time
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Literal, get_args

from langchain_core.callbacks import get_usage_metadata_callback
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from agentic_core.services import rag_service
from experiments.four_way.clients import adapter_model, variant_model, variant_model_settings
from experiments.four_way.run_variants import build_results_path
from experiments.triage.prompts import build_base_triage_messages, build_full_rules_messages
from experiments.triage.schema import TriageDecision, TriageMessage, load_triage_messages, parse_triage_decision

TriageVariantName = Literal["A", "B", "C0", "D"]

MESSAGES_PATH = Path("experiments/triage/triage_messages.jsonl")
RESULTS_DIR = Path("experiments/triage/results")
SOP_FILE_NAME = "customer_support_sop.md"

# The pass bar, agreed before the first run.
REQUIRED_ALL_CORRECT_RATE = 0.9
MAXIMUM_P95_LATENCY_SECONDS = 3.0


class TriageAnswer(BaseModel):
    """What one variant returned for one message."""

    raw_output: str
    # None when the reply is not valid or the call failed.
    decision: TriageDecision | None
    latency_seconds: float
    input_tokens: int | None
    output_tokens: int | None
    error_message: str = ""


class TriageScore(BaseModel):
    """Code-based scores of one variant's decision on one message."""

    variant: TriageVariantName
    message_id: str
    label_reason: str
    expected_decision: TriageDecision
    category_correct: bool
    escalate_to_correct: bool
    urgency_correct: bool
    all_correct: bool
    triage_answer: TriageAnswer


class TriageSummary(BaseModel):
    """Totals of one variant over all messages."""

    variant: TriageVariantName
    message_count: int
    json_valid_rate: float
    category_accuracy: float
    escalate_to_accuracy: float
    urgency_accuracy: float
    all_correct_rate: float
    latency_p95_seconds: float
    mean_input_tokens: float | None
    mean_output_tokens: float | None
    error_count: int
    passes_bar: bool


class TriageRun(BaseModel):
    """One run of the script, the settings it ran with and all scores."""

    model_name: str
    model_base_url: str
    # None means that D did not run.
    adapter_name: str | None
    split: Literal["dev", "test"] = "dev"
    created_at: datetime
    summaries: list[TriageSummary]
    scores: list[TriageScore]


async def answer_message(variant: TriageVariantName, message_text: str, llm: BaseChatModel) -> TriageAnswer:
    """Sort one message with one variant and record the reply, time and tokens."""
    raw_output = ""
    error_message = ""

    # C0's search counts into the latency.
    start_time = time.perf_counter()
    with get_usage_metadata_callback() as usage_callback:
        try:
            if variant in ("A", "D"):
                messages = build_base_triage_messages(message_text)
            elif variant == "B":
                messages = build_full_rules_messages(message_text)
            else:
                # "worker" is the only role that can see the SOP.
                chunks = await rag_service.search(message_text, "worker", SOP_FILE_NAME)
                messages = build_full_rules_messages(message_text, chunks)
            reply = await llm.ainvoke(messages)
            raw_output = str(reply.content)
        except Exception as error:  # noqa: BLE001 - one failed message must not lose the whole run
            error_message = str(error) or type(error).__name__
    latency_seconds = time.perf_counter() - start_time

    try:
        decision = parse_triage_decision(raw_output)
    except ValueError:
        decision = None

    token_usages = list(usage_callback.usage_metadata.values())
    return TriageAnswer(
        raw_output=raw_output,
        decision=decision,
        latency_seconds=latency_seconds,
        input_tokens=sum(usage["input_tokens"] for usage in token_usages) if token_usages else None,
        output_tokens=sum(usage["output_tokens"] for usage in token_usages) if token_usages else None,
        error_message=error_message,
    )


def score_decision(
    variant: TriageVariantName, triage_message: TriageMessage, triage_answer: TriageAnswer
) -> TriageScore:
    """Compare one decision with the expected decision, field by field."""
    decision = triage_answer.decision
    expected_decision = triage_message.expected_decision
    return TriageScore(
        variant=variant,
        message_id=triage_message.id,
        label_reason=triage_message.label_reason,
        expected_decision=expected_decision,
        category_correct=decision is not None and decision.category == expected_decision.category,
        escalate_to_correct=decision is not None and decision.escalate_to == expected_decision.escalate_to,
        urgency_correct=decision is not None and decision.urgency == expected_decision.urgency,
        all_correct=decision == expected_decision,
        triage_answer=triage_answer,
    )


def summarize_scores(variant: TriageVariantName, scores: list[TriageScore]) -> TriageSummary:
    """Total the scores of one variant; scores must not be empty."""
    triage_answers = [score.triage_answer for score in scores]
    sorted_latencies = sorted(answer.latency_seconds for answer in triage_answers)
    latency_p95_seconds = sorted_latencies[math.ceil(0.95 * len(scores)) - 1]
    all_correct_rate = mean(float(score.all_correct) for score in scores)
    input_token_counts = [answer.input_tokens for answer in triage_answers if answer.input_tokens is not None]
    output_token_counts = [answer.output_tokens for answer in triage_answers if answer.output_tokens is not None]
    return TriageSummary(
        variant=variant,
        message_count=len(scores),
        json_valid_rate=mean(float(answer.decision is not None) for answer in triage_answers),
        category_accuracy=mean(float(score.category_correct) for score in scores),
        escalate_to_accuracy=mean(float(score.escalate_to_correct) for score in scores),
        urgency_accuracy=mean(float(score.urgency_correct) for score in scores),
        all_correct_rate=all_correct_rate,
        latency_p95_seconds=latency_p95_seconds,
        mean_input_tokens=mean(input_token_counts) if input_token_counts else None,
        mean_output_tokens=mean(output_token_counts) if output_token_counts else None,
        error_count=sum(bool(answer.error_message) for answer in triage_answers),
        passes_bar=all_correct_rate >= REQUIRED_ALL_CORRECT_RATE and latency_p95_seconds < MAXIMUM_P95_LATENCY_SECONDS,
    )


async def run_triage(
    variants: list[TriageVariantName], limit: int | None, split: Literal["dev", "test"] = "dev"
) -> TriageRun:
    """Run each variant on the messages of one split and return the scored run."""
    split_messages = [
        triage_message for triage_message in load_triage_messages(MESSAGES_PATH) if triage_message.split == split
    ][:limit]
    if not split_messages:
        raise SystemExit(f"No {split} messages to run in {MESSAGES_PATH}")

    llm = variant_model()
    # Built before the first message, so a missing adapter name stops the run at once.
    adapter_llm = adapter_model() if "D" in variants else llm

    summaries: list[TriageSummary] = []
    scores: list[TriageScore] = []
    for variant in variants:
        variant_scores: list[TriageScore] = []
        # One at a time: parallel calls would distort the latency.
        for triage_message in split_messages:
            triage_answer = await answer_message(
                variant, triage_message.message_text, adapter_llm if variant == "D" else llm
            )
            score = score_decision(variant, triage_message, triage_answer)
            variant_scores.append(score)
            print(
                f"{variant} {score.message_id}: category={score.category_correct} "
                f"escalate_to={score.escalate_to_correct} urgency={score.urgency_correct} "
                f"{triage_answer.latency_seconds:.1f}s {triage_answer.error_message}".rstrip()
            )
        summaries.append(summarize_scores(variant, variant_scores))
        scores.extend(variant_scores)

    return TriageRun(
        model_name=variant_model_settings.name,
        model_base_url=variant_model_settings.base_url,
        adapter_name=variant_model_settings.adapter_name if "D" in variants else None,
        split=split,
        created_at=datetime.now(),
        summaries=summaries,
        scores=scores,
    )


def main() -> None:
    """Read the arguments, run the variants, and save and print the results."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variants", nargs="+", choices=get_args(TriageVariantName), default=["A", "B", "C0"])
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--limit", type=int, default=None, help="run only the first N messages, dev split only")
    arguments = parser.parse_args()

    # Model names hold ":" or "/", which Windows file names do not allow.
    file_safe_model_name = re.sub(r"[^A-Za-z0-9._-]", "-", variant_model_settings.name)
    # Before the run, so a refused test run costs no model time.
    results_path = build_results_path(RESULTS_DIR, f"triage-{file_safe_model_name}", arguments.split, arguments.limit)

    triage_run = asyncio.run(run_triage(arguments.variants, arguments.limit, arguments.split))

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    results_path.write_text(triage_run.model_dump_json(indent=2), encoding="utf-8")

    for summary in triage_run.summaries:
        print(" ".join(f"{name}={value}" for name, value in summary.model_dump().items()))
    print(f"Saved to {results_path}")


if __name__ == "__main__":
    main()
