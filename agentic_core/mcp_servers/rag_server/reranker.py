from functools import lru_cache

from fastembed.rerank.cross_encoder import TextCrossEncoder

from rag_ingestion.config import settings


# Cached, so the model loads once, and only if something calls it.
@lru_cache
def load_reranker() -> TextCrossEncoder:
    """Return the cross-encoder model named in the settings."""
    return TextCrossEncoder(model_name=settings.rerank_model)


def rerank_scores(query: str, texts: list[str]) -> list[float]:
    """Score each text against the query, in the order given; higher is better."""
    if not texts:
        return []
    return list(load_reranker().rerank(query, texts))
