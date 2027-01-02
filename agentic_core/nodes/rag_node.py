from functools import lru_cache

from langchain_core.language_models import BaseChatModel

from agentic_core.configs.config import settings
from agentic_core.models.models import RetrievalAttempt
from agentic_core.services import rag_service
from agentic_core.services.execution_service import (
    missing_refs,
    missing_refs_error,
    resolve_step_inputs,
    step_result_key,
)
from agentic_core.services.llm_factory import create_chat_model
from agentic_core.state.models.plan_models import PlanStep, StepResult
from agentic_core.state.state import State


@lru_cache
def _grader_model() -> BaseChatModel:
    """Return the cached model that grades retrieved chunks."""
    return create_chat_model()


def _build_query(step: PlanStep, inputs: dict) -> str:
    """Build the search query from the step description and its resolved inputs."""
    if not inputs:
        return step.description
    context = ", ".join(f"{name}={value}" for name, value in inputs.items())
    return f"{step.description} ({context})"


async def rag_node(state: State, *, step: PlanStep) -> dict:
    """Run one RAG step and record its chunks, or its error, in the state."""
    key = step_result_key(step.branch_id, step.approach_rank, step.step_id)
    missing = missing_refs(step, state.step_results)
    if missing:
        step_result = missing_refs_error(step, missing)
        return {"step_results": {key: step_result}, "trace": [f"rag[{step.step_id}]: skipped — {step_result.error}"]}

    inputs = resolve_step_inputs(step, state.step_results)
    query = _build_query(step, inputs)

    retrieval_attempts: list[RetrievalAttempt] = []
    try:
        if settings.rag_graded_retrieval:
            graded_result = await rag_service.search_with_grading(
                query, state.role, source_file=step.resource, llm=_grader_model()
            )
            chunks = graded_result.chunks
            retrieval_attempts = graded_result.attempts
        else:
            chunks = await rag_service.search(query, state.role, source_file=step.resource)

    except Exception as exc:  # noqa: BLE001 - any failure becomes a step error, not a graph crash
        step_result = StepResult(
            step_id=step.step_id,
            branch_id=step.branch_id,
            approach_rank=step.approach_rank,
            source=step.source,
            resource=step.resource,
            description=step.description,
            inputs=inputs,
            error=str(exc),
        )
        return {"step_results": {key: step_result}, "trace": [f"rag[{step.step_id}]: error — {exc}"]}

    step_result = StepResult(
        step_id=step.step_id,
        branch_id=step.branch_id,
        approach_rank=step.approach_rank,
        source=step.source,
        resource=step.resource,
        description=step.description,
        inputs=inputs,
        operation_summary=f"Retrieved {len(chunks)} chunk(s) from {step.resource}",
        output=[chunk.model_dump() for chunk in chunks],
    )
    attempt_trace_lines = [
        f"rag[{step.step_id}]: searched '{attempt.search_query}', {attempt.chunk_count} chunk(s), "
        f"sufficient={attempt.is_sufficient}, reason={attempt.grade_reason}"
        for attempt in retrieval_attempts
    ]
    trace_msg = f"rag[{step.step_id}]: {len(chunks)} chunk(s) from {step.resource}"
    return {"step_results": {key: step_result}, "trace": [*attempt_trace_lines, trace_msg]}
