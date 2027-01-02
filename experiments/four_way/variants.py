"""Runs one question through one variant of the offline comparison."""

import time
from typing import Literal

from langchain_core.callbacks import get_usage_metadata_callback
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field

from agentic_core.models.models import RetrievedChunk
from agentic_core.services import rag_service
from experiments.four_way.prompts import build_base_messages, build_prompted_messages
from experiments.four_way.schema import PolicyAnswer, parse_answer

VariantName = Literal["A", "B", "C0", "C", "D"]


class VariantAnswer(BaseModel):
    """What one variant returned for one question."""

    variant: VariantName
    raw_output: str
    # None when the reply is not valid or the call failed.
    parsed_answer: PolicyAnswer | None
    latency_seconds: float
    input_tokens: int | None
    output_tokens: int | None
    retrieved_chunks: list[RetrievedChunk] = Field(default_factory=list)
    grading_failed: bool = False
    error_message: str = ""


async def run_variant(
    variant: VariantName,
    question: str,
    role: str,
    llm: BaseChatModel,
    role_documents: dict[str, str],
) -> VariantAnswer:
    """Answer one question with one variant and record the reply, time and tokens."""
    raw_output = ""
    error_message = ""
    grading_failed = False
    retrieved_chunks: list[RetrievedChunk] = []

    # Retrieval counts into the latency, and the callback also counts C's grading call.
    start_time = time.perf_counter()
    with get_usage_metadata_callback() as usage_callback:
        try:
            if variant in ("A", "D"):
                messages = build_base_messages(question, role)
            elif variant == "B":
                messages = build_prompted_messages(question, role, role_documents)
            else:
                if variant == "C0":
                    retrieved_chunks = await rag_service.search(question, role)
                else:
                    graded_result = await rag_service.search_with_grading(question, role, llm=llm)
                    retrieved_chunks = graded_result.chunks
                    # The first search is always graded, so no verdict on it means the grading call failed.
                    grading_failed = graded_result.attempts[0].is_sufficient is None
                messages = build_prompted_messages(question, role, role_documents, retrieved_chunks)
            reply = await llm.ainvoke(messages)
            raw_output = str(reply.content)
        except Exception as error:  # noqa: BLE001 - one failed question must not lose the whole run
            error_message = str(error) or type(error).__name__
    latency_seconds = time.perf_counter() - start_time

    # No repair of the text: JSON validity is a measured result.
    try:
        parsed_answer = parse_answer(raw_output)
    except ValueError:
        parsed_answer = None

    token_usages = list(usage_callback.usage_metadata.values())
    return VariantAnswer(
        variant=variant,
        raw_output=raw_output,
        parsed_answer=parsed_answer,
        latency_seconds=latency_seconds,
        input_tokens=sum(usage["input_tokens"] for usage in token_usages) if token_usages else None,
        output_tokens=sum(usage["output_tokens"] for usage in token_usages) if token_usages else None,
        retrieved_chunks=retrieved_chunks,
        grading_failed=grading_failed,
        error_message=error_message,
    )
