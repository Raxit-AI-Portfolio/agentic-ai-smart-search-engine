from pydantic import BaseModel


class RetrievedChunk(BaseModel):
    text: str
    source_file: str
    header_path: str
    score: float


class RetrievalGrade(BaseModel):
    """The grader model's verdict on one set of retrieved chunks."""

    is_sufficient: bool
    reason: str
    rewritten_query: str = ""


class RetrievalAttempt(BaseModel):
    """One search made by graded retrieval, kept for the trace."""

    search_query: str
    chunk_count: int
    is_sufficient: bool | None = None
    grade_reason: str = ""


class RerankerStatus(BaseModel):
    """The status of the reranker tool on the RAG server."""

    rerank_enabled: bool
    rerank_model: str


class GradedSearchResult(BaseModel):
    """The chunks graded retrieval returns, with the searches that led to them."""

    chunks: list[RetrievedChunk]
    attempts: list[RetrievalAttempt]
