"""Planner-only routing eval over routing_cases.json. Run from repo root:

    python -m tests.eval.run_routing --runs 3
    python -m tests.eval.run_routing --catalog manager

Needs the MCP servers, their databases and the LiteLLM proxy. No login is needed,
because the catalog depends only on the role.
"""

import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path

from langchain_core.callbacks import get_usage_metadata_callback
from pydantic import BaseModel, Field, TypeAdapter

from agentic_core.configs.config import settings
from agentic_core.nodes.intent_node import intent_node
from agentic_core.nodes.planning_node import planning_node
from agentic_core.services.planning_service import build_catalog
from agentic_core.state.models.plan_models import PlanStep, Source
from agentic_core.state.state import Role, State

EVAL_FOLDER = Path(__file__).parent


class ExpectedStep(BaseModel):
    """One step the planner should produce for a test question."""

    source: Source
    # Any one of these resource ids is a correct choice.
    accepted_resources: list[str]
    # Literal values the planner must supply, as {parameter name: value}.
    expected_params: dict[str, str] = Field(default_factory=dict)


class RoutingTestQuestion(BaseModel):
    """One entry of routing_cases.json: a question and the plan expected for it."""

    question_id: str
    # simple | multi_source | tricky_args | parallel | no_source | missing_param
    question_type: str
    role: Role
    query: str
    # Empty when no step is expected.
    expected_steps: list[ExpectedStep]
    # Parameters no step may fill, because the question does not give the value.
    forbidden_param_names: list[str] = Field(default_factory=list)
    # False: steps must be independent. True: one step must depend on another. None: not checked.
    expects_dependency: bool | None = None


class RunRecord(BaseModel):
    """The outcome of one run of one test question."""

    question_id: str
    question_type: str
    run_number: int
    checks: dict[str, bool]
    planned_steps: list[PlanStep] = Field(default_factory=list)
    latency_s: float | None = None
    total_tokens: int = 0
    # Kept apart because providers price input and output differently.
    input_tokens: int = 0
    output_tokens: int = 0
    error: str | None = None


def has_expected_params(expected_step: ExpectedStep, planned_step: PlanStep) -> bool:
    """Return True when the planned step supplies every expected value, ignoring case."""
    # SQL functions name their arguments p_order_id where the API says order_id.
    planned_values = {param.name.removeprefix("p_"): param.value.casefold() for param in planned_step.input_params}
    return all(
        planned_values.get(param_name) == expected_value.casefold()
        for param_name, expected_value in expected_step.expected_params.items()
    )


def score(test_question: RoutingTestQuestion, planned_steps: list[PlanStep]) -> dict[str, bool]:
    """Check the planned steps of one run against the expected steps."""
    unused_steps = planned_steps.copy()
    step_pairs: list[tuple[ExpectedStep, PlanStep | None]] = []
    # Pair each expected step with one unused planned step of the same source and an accepted resource, or None.
    for expected_step in test_question.expected_steps:
        matching_step = next(
            (
                planned_step
                for planned_step in unused_steps
                if planned_step.source == expected_step.source
                and planned_step.resource in expected_step.accepted_resources
            ),
            None,
        )
        if matching_step is not None:
            unused_steps.remove(matching_step)
        step_pairs.append((expected_step, matching_step))

    checks = {
        # Did the planner produce every expected step?
        "resources": all(matching_step is not None for _, matching_step in step_pairs),
        # Did the planner avoid steps that nobody expected?
        "no_extra": not unused_steps,
    }

    # Did the planner supply the right values and invent none? Checked only if the question defines parameters.
    defines_params = any(expected_step.expected_params for expected_step in test_question.expected_steps)
    if defines_params or test_question.forbidden_param_names:
        # A missing step must not count as having the right arguments.
        values_correct = all(
            matching_step is not None and has_expected_params(expected_step, matching_step)
            for expected_step, matching_step in step_pairs
            if expected_step.expected_params
        )
        forbidden_used = any(
            param.name.removeprefix("p_") in test_question.forbidden_param_names
            for planned_step in planned_steps
            for param in planned_step.input_params
        )
        checks["arguments"] = values_correct and not forbidden_used

    # Are the steps chained or independent as expected? Checked only if the question says which.
    if test_question.expects_dependency is not None:
        has_dependency = any(planned_step.depends_on for planned_step in planned_steps)
        checks["dependency"] = has_dependency == test_question.expects_dependency

    return checks


async def plan_question(test_question: RoutingTestQuestion) -> list[PlanStep]:
    """Run the intent and planning nodes and return the rank-1 steps of all branches."""
    state = State(query=test_question.query, role=test_question.role, authorization_header="")
    state = state.model_copy(update=await intent_node(state))
    planning_update = await planning_node(state)
    return [
        planned_step
        for branch in planning_update["branches"].values()
        for planned_step in branch.approaches[0].steps
    ]


async def run_question(test_question: RoutingTestQuestion, run_number: int) -> RunRecord:
    """Plan and score one test question once, recording latency and token use."""
    record = RunRecord(
        question_id=test_question.question_id,
        question_type=test_question.question_type,
        run_number=run_number,
        checks={"crashed": False},
    )
    start_time = time.perf_counter()
    with get_usage_metadata_callback() as usage_callback:
        try:
            record.planned_steps = await plan_question(test_question)
            record.checks = score(test_question, record.planned_steps)
            record.latency_s = round(time.perf_counter() - start_time, 2)
        except Exception as error:
            record.error = str(error)
    usages = usage_callback.usage_metadata.values()
    record.total_tokens = sum(usage.get("total_tokens", 0) for usage in usages)
    record.input_tokens = sum(usage.get("input_tokens", 0) for usage in usages)
    record.output_tokens = sum(usage.get("output_tokens", 0) for usage in usages)
    return record


def summarize(records: list[RunRecord], runs_per_question: int) -> dict:
    """Build the totals over all runs: pass rates, pass^3 counts, latency and tokens."""
    results_by_check: dict[str, list[bool]] = {}
    for record in records:
        for check_name, passed in record.checks.items():
            results_by_check.setdefault(check_name, []).append(passed)

    # A question passes only if every check passes in every one of its runs.
    passed_all_runs: dict[str, bool] = {}
    type_by_question_id: dict[str, str] = {}
    for record in records:
        earlier_runs_passed = passed_all_runs.get(record.question_id, True)
        passed_all_runs[record.question_id] = earlier_runs_passed and all(record.checks.values())
        type_by_question_id[record.question_id] = record.question_type

    pass_count_by_type: dict[str, str] = {}
    for question_type in sorted(set(type_by_question_id.values())):
        ids_of_type = [qid for qid, found_type in type_by_question_id.items() if found_type == question_type]
        pass_count_by_type[question_type] = f"{sum(passed_all_runs[qid] for qid in ids_of_type)}/{len(ids_of_type)}"

    latencies = [record.latency_s for record in records if record.latency_s is not None]
    token_counts = [record.total_tokens for record in records if record.total_tokens]
    return {
        "model": settings.agent_model,
        "runs_per_question": runs_per_question,
        "question_count": len(passed_all_runs),
        "pass_rate_by_check": {name: round(sum(results) / len(results), 3) for name, results in results_by_check.items()},
        "pass_all_runs": f"{sum(passed_all_runs.values())}/{len(passed_all_runs)}",
        "pass_count_by_type": pass_count_by_type,
        "latency_p50_s": statistics.median(latencies) if latencies else None,
        "tokens_median": statistics.median(token_counts) if token_counts else None,
        # Totals over all runs, to work out the cost per model.
        "input_tokens_total": sum(record.input_tokens for record in records),
        "output_tokens_total": sum(record.output_tokens for record in records),
    }


async def main(runs_per_question: int) -> None:
    """Run every test question several times, then print and save the routing results."""
    questions_json = (EVAL_FOLDER / "routing_cases.json").read_text(encoding="utf-8")
    test_questions = TypeAdapter(list[RoutingTestQuestion]).validate_json(questions_json)

    records: list[RunRecord] = []
    for test_question in test_questions:
        for run_number in range(1, runs_per_question + 1):
            record = await run_question(test_question, run_number)
            records.append(record)
            print(record.question_id, run_number, record.checks, record.latency_s, record.total_tokens, record.error or "")

    summary = summarize(records, runs_per_question)
    results_folder = EVAL_FOLDER / "results"
    results_folder.mkdir(exist_ok=True)
    # Windows does not allow ":" in a file name (qwen2.5:3b).
    results_path = results_folder / f"routing_{settings.agent_model.replace(':', '_')}.json"
    detail = [record.model_dump(mode="json") for record in records]
    results_path.write_text(json.dumps({"summary": summary, "detail": detail}, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))


async def print_resource_catalog(role: Role) -> None:
    """Print the resource ids a role can use, to help write expected steps."""
    for entry in await build_catalog(role):
        print(entry.source, entry.resource_id)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--catalog", choices=["customer", "worker", "manager"])
    arguments = parser.parse_args()
    if arguments.catalog:
        asyncio.run(print_resource_catalog(arguments.catalog))
    else:
        asyncio.run(main(arguments.runs))
