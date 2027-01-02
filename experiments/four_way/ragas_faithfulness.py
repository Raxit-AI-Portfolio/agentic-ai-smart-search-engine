"""Score with Ragas how well the answers of C0 and C are supported by the chunks they retrieved.

Run as: python -m experiments.four_way.ragas_faithfulness RESULTS_FILE [--limit N]

Runs in its own virtual environment with experiments/four_way/requirements-ragas.txt, so Ragas cannot change the
packages of the app. Reads the saved results only; no search and no model under test. Needs the LiteLLM proxy.
Imports nothing from the runner, which would need the packages of the app.
"""

import argparse
import asyncio
import json
import math
import os
from datetime import datetime
from pathlib import Path
from statistics import mean

from pydantic import BaseModel

from agentic_core.configs.config import settings

GOLDEN_PATH = Path("experiments/four_way/golden.jsonl")
# The variants that search. A, B and D have no chunks to check an answer against.
SCORED_VARIANTS = ("C0", "C")


class FaithfulnessSample(BaseModel):
    """One answer with the chunks the variant saw."""

    question_id: str
    variant: str
    question: str
    answer: str
    retrieved_contexts: list[str]


class FaithfulnessScore(BaseModel):
    """The share of the claims in one answer that the chunks support."""

    question_id: str
    variant: str
    answer: str
    # None when Ragas failed on this answer.
    faithfulness: float | None
    error_message: str = ""


class FaithfulnessSummary(BaseModel):
    """Faithfulness of one variant."""

    variant: str
    scored_count: int
    mean_faithfulness: float | None
    fully_supported_count: int
    error_count: int


class FaithfulnessRun(BaseModel):
    """The scores of one results file."""

    results_file: str
    judge_model_name: str
    ragas_version: str
    created_at: datetime
    summaries: list[FaithfulnessSummary]
    scores: list[FaithfulnessScore]


def load_samples(results_path: Path) -> list[FaithfulnessSample]:
    """Return the answers of C0 and C that hold claims: not declined, and made with chunks."""
    questions_by_id = {}
    for line in GOLDEN_PATH.read_text(encoding="utf-8").splitlines():
        if line.strip():
            golden_item = json.loads(line)
            questions_by_id[golden_item["id"]] = golden_item["question"]

    samples: list[FaithfulnessSample] = []
    for question_score in json.loads(results_path.read_text(encoding="utf-8"))["question_scores"]:
        variant_answer = question_score["variant_answer"]
        parsed_answer = variant_answer["parsed_answer"]
        if variant_answer["variant"] not in SCORED_VARIANTS or parsed_answer is None:
            continue
        if parsed_answer["abstain"] or not parsed_answer["answer"] or not variant_answer["retrieved_chunks"]:
            continue
        samples.append(
            FaithfulnessSample(
                question_id=question_score["question_id"],
                variant=variant_answer["variant"],
                question=questions_by_id[question_score["question_id"]],
                answer=parsed_answer["answer"],
                # Labelled the same way as in the prompt of the variant.
                retrieved_contexts=[
                    f"[{chunk['source_file']} | {chunk['header_path']}]\n{chunk['text']}"
                    for chunk in variant_answer["retrieved_chunks"]
                ],
            )
        )
    return samples


def build_metric():
    """Return the Ragas faithfulness metric, connected to the judge model through LiteLLM."""
    # Before the import: Ragas reports usage to its maintainers unless this is set.
    os.environ.setdefault("RAGAS_DO_NOT_TRACK", "true")
    from openai import AsyncOpenAI
    from ragas.llms import llm_factory
    from ragas.metrics.collections import Faithfulness

    client = AsyncOpenAI(
        base_url=settings.litellm_base_url,
        api_key=settings.litellm_master_key.get_secret_value(),
        timeout=60,
        max_retries=2,
    )
    # A long answer has many claims, and the default of 1024 tokens could cut the reply off.
    llm = llm_factory(settings.judge_model, client=client, max_tokens=4096)
    # Ragas sends both by default, and LiteLLM rejects temperature for the Gemini judge model.
    llm.model_args.pop("temperature", None)
    llm.model_args.pop("top_p", None)
    return Faithfulness(llm=llm)


async def score_samples(samples: list[FaithfulnessSample]) -> list[FaithfulnessScore]:
    """Score each answer, one at a time to stay within API rate limits."""
    metric = build_metric()
    scores: list[FaithfulnessScore] = []
    for number, sample in enumerate(samples, start=1):
        faithfulness: float | None = None
        error_message = ""
        try:
            result = await metric.ascore(
                user_input=sample.question,
                response=sample.answer,
                retrieved_contexts=sample.retrieved_contexts,
            )
            # Ragas returns NaN when it finds no claim in the answer.
            value = float(result.value)
            if not math.isnan(value):
                faithfulness = value
            else:
                error_message = "Ragas found no claim in the answer."
        except Exception as error:  # noqa: BLE001 - one failed answer must not stop the run
            error_message = str(error) or type(error).__name__
        print(f"{number}/{len(samples)} {sample.variant} {sample.question_id}: {faithfulness} {error_message}".rstrip())
        scores.append(
            FaithfulnessScore(
                question_id=sample.question_id,
                variant=sample.variant,
                answer=sample.answer,
                faithfulness=faithfulness,
                error_message=error_message,
            )
        )
    return scores


def summarize(variant: str, scores: list[FaithfulnessScore]) -> FaithfulnessSummary:
    """Total the scores of one variant."""
    values = [score.faithfulness for score in scores if score.faithfulness is not None]
    return FaithfulnessSummary(
        variant=variant,
        scored_count=len(values),
        mean_faithfulness=mean(values) if values else None,
        fully_supported_count=sum(value == 1.0 for value in values),
        error_count=len(scores) - len(values),
    )


def main() -> None:
    """Read the results file name, score it, and save and print the scores."""
    parser = argparse.ArgumentParser(description="Score the faithfulness of C0 and C with Ragas.")
    parser.add_argument("results_file", type=Path)
    parser.add_argument("--limit", type=int, default=None, help="score only the first N answers")
    arguments = parser.parse_args()

    samples = load_samples(arguments.results_file)[: arguments.limit]
    if not samples:
        raise SystemExit(f"{arguments.results_file} holds no answer of C0 or C to score.")
    scores = asyncio.run(score_samples(samples))

    from importlib.metadata import version

    faithfulness_run = FaithfulnessRun(
        results_file=arguments.results_file.name,
        judge_model_name=settings.judge_model,
        ragas_version=version("ragas"),
        created_at=datetime.now(),
        summaries=[
            summarize(variant, [score for score in scores if score.variant == variant]) for variant in SCORED_VARIANTS
        ],
        scores=scores,
    )
    # A trial gets its own name, so it cannot be mistaken for the full result.
    suffix = "-ragas.json" if arguments.limit is None else "-ragas-trial.json"
    output_path = arguments.results_file.with_name(f"{arguments.results_file.stem}{suffix}")
    output_path.write_text(faithfulness_run.model_dump_json(indent=2), encoding="utf-8")

    for summary in faithfulness_run.summaries:
        print(summary)
    print(output_path)


if __name__ == "__main__":
    main()
