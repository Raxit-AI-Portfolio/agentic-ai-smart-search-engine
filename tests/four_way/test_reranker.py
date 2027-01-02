"""Unit tests for the reranker flag in the RAG server backend."""

import pytest
from pydantic import BaseModel, Field

from agentic_core.mcp_servers.rag_server import backend, reranker

CHUNK_IDS = ["chunk_1", "chunk_2", "chunk_3", "chunk_4", "chunk_5", "chunk_6"]


class SearchCalls(BaseModel):
    """What the fake searches and the fake reranker received."""

    vector_top_k: list[int] = Field(default_factory=list)
    bm25_top_k: list[int] = Field(default_factory=list)
    reranked_texts: list[list[str]] = Field(default_factory=list)


@pytest.fixture
def search_calls(monkeypatch: pytest.MonkeyPatch) -> SearchCalls:
    """Replace the corpus, both searches and the reranker with fixed fakes."""
    calls = SearchCalls()
    corpus_by_id = {
        chunk_id: {"text": chunk_id, "source_file": "policy.md", "header_path": "Policy"} for chunk_id in CHUNK_IDS
    }

    def fake_vector_search(query: str, role: str, top_k: int, source_file: str | None) -> list[str]:
        """Record top_k and return every chunk in a fixed order."""
        calls.vector_top_k.append(top_k)
        return CHUNK_IDS

    def fake_bm25_search(query: str, role: str, top_k: int, source_file: str | None, state: dict) -> list[str]:
        """Record top_k and return the first two chunks."""
        calls.bm25_top_k.append(top_k)
        return CHUNK_IDS[:2]

    def fake_rerank_scores(query: str, texts: list[str]) -> list[float]:
        """Record the texts and score later texts higher, which reverses the RRF order."""
        calls.reranked_texts.append(texts)
        return [float(position) for position in range(len(texts))]

    monkeypatch.setattr(backend, "_load_bm25_state", lambda: {"corpus_by_id": corpus_by_id})
    monkeypatch.setattr(backend, "_vector_search", fake_vector_search)
    monkeypatch.setattr(backend, "_bm25_search", fake_bm25_search)
    monkeypatch.setattr(backend, "rerank_scores", fake_rerank_scores)
    return calls


def test_flag_off_keeps_rrf_order_and_candidates(search_calls: SearchCalls, monkeypatch: pytest.MonkeyPatch) -> None:
    """With the flag off, both searches take 10 and the RRF order is kept."""
    monkeypatch.setattr(backend.settings, "rerank_enabled", False)

    chunks = backend.search("return policy", "customer")

    assert search_calls.vector_top_k == [10]
    assert search_calls.bm25_top_k == [10]
    assert search_calls.reranked_texts == []
    assert [chunk.text for chunk in chunks] == CHUNK_IDS[:5]


def test_flag_on_reranks_wider_candidates(search_calls: SearchCalls, monkeypatch: pytest.MonkeyPatch) -> None:
    """With the flag on, 20 candidates are reranked once and cut to top_k."""
    monkeypatch.setattr(backend.settings, "rerank_enabled", True)

    chunks = backend.search("return policy", "customer", top_k=3)

    assert search_calls.vector_top_k == [20]
    assert search_calls.bm25_top_k == [20]
    assert search_calls.reranked_texts == [CHUNK_IDS]
    assert [chunk.text for chunk in chunks] == ["chunk_6", "chunk_5", "chunk_4"]
    assert [chunk.score for chunk in chunks] == [5.0, 4.0, 3.0]


def test_empty_texts_do_not_load_the_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Scoring no texts returns an empty list without loading the reranker."""

    def fail_to_load() -> None:
        """Fail the test if the model is requested."""
        raise AssertionError("reranker model must not load")

    monkeypatch.setattr(reranker, "load_reranker", fail_to_load)

    assert reranker.rerank_scores("q", []) == []
