from langchain_core.language_models import BaseChatModel

from agentic_core.models.models import (
    GradedSearchResult,
    RerankerStatus,
    RetrievalAttempt,
    RetrievalGrade,
    RetrievedChunk,
)
from agentic_core.prompts.rag_prompts import GRADING_SYSTEM_PROMPT, build_grading_prompt
from agentic_core.services.mcp_client import call_tool


async def search(query: str, role: str, source_file: str | None = None) -> list[RetrievedChunk]:
    rows = await call_tool("rag", "search_documents", {"query": query, "role": role, "source_file": source_file})
    return [RetrievedChunk(**row) for row in rows]


async def get_reranker_status() -> RerankerStatus:
    """Get the status of the reranker tool on the RAG server."""
    payload = await call_tool("rag", "describe_reranker")
    return RerankerStatus.model_validate(payload)


async def search_with_grading(
    query: str, role: str, source_file: str | None = None, *, llm: BaseChatModel, max_rewrites: int = 1
) -> GradedSearchResult:
    """Search, grade the chunks, and search again with a rewritten query if they fall short."""
    grader = llm.with_structured_output(RetrievalGrade)
    search_query = query
    attempts: list[RetrievalAttempt] = []
    chunks: list[RetrievedChunk] = []
    for rewrite_number in range(max_rewrites + 1):
        chunks = await search(search_query, role, source_file)
        attempt = RetrievalAttempt(search_query=search_query, chunk_count=len(chunks))
        attempts.append(attempt)
        # No retry is left, so a grade could not change anything.
        if rewrite_number == max_rewrites:
            break
        # Grade against the original query, so a rewrite cannot drift from what was asked.
        messages = [("system", GRADING_SYSTEM_PROMPT), ("human", build_grading_prompt(query, chunks))]
        try:
            # LangChain types this as dict or BaseModel; validating gives a RetrievalGrade.
            grade = RetrievalGrade.model_validate(await grader.ainvoke(messages))
        except Exception as error:  # noqa: BLE001 - a failed grade must not lose the retrieved chunks
            attempt.grade_reason = str(error)
            break
        attempt.is_sufficient = grade.is_sufficient
        attempt.grade_reason = grade.reason
        if grade.is_sufficient or not grade.rewritten_query.strip():
            break
        search_query = grade.rewritten_query
    return GradedSearchResult(chunks=chunks, attempts=attempts)


async def list_permissions() -> dict[str, list[str]]:
    return await call_tool("rag", "list_document_permissions") or {}


async def describe_objects() -> dict[str, str]:
    return await call_tool("rag", "describe_documents") or {}
