from agentic_core.models.models import RetrievedChunk

GRADING_SYSTEM_PROMPT = """You grade document chunks retrieved for a search query.

Rules:
- Decide whether the chunks hold enough information to answer the query.
- Judge only from the chunks, not from your own knowledge.
- If the chunks are not enough, write a rewritten search query. Keep the same
  intent and concrete values (ids, dates, amounts). Use different wording.
- If the chunks are enough, leave the rewritten query empty.
"""


def build_grading_prompt(search_query: str, chunks: list[RetrievedChunk]) -> str:
    """Build the grading message from the search query and the retrieved chunks."""
    chunks_text = "\n\n".join(f"[{chunk.source_file} | {chunk.header_path}]\n{chunk.text}" for chunk in chunks)
    return f"Search query: {search_query}\n\nRetrieved chunks:\n{chunks_text or '(no chunks retrieved)'}"
