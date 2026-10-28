"""Cohere Rerank — fast relevance scoring for retrieved chunks.

Used by RELEVANCE_GRADER=rerank|hybrid in place of (or before) the LLM
grader. Scores are 0-1 but on a different scale than the LLM rubric, so the
RERANK_* thresholds must be calibrated on the eval set.
"""

from ..config import get_settings
from .embeddings import _client as _cohere_client


def rerank(query: str, chunks: list[dict], top_n: int) -> list[dict]:
    """Returns up to `top_n` chunks, most relevant first, each with a
    `rerank_score`."""
    if not chunks:
        return []
    resp = _cohere_client().rerank(
        model=get_settings().rerank_model,
        query=query,
        documents=[c.get("text", "") for c in chunks],
        top_n=min(top_n, len(chunks)),
    )
    return [
        {**chunks[result.index], "rerank_score": float(result.relevance_score)}
        for result in resp.results
    ]
