"""Phase 3 — Hybrid Retrieval and Ranking.

Step 1: simultaneous semantic + keyword (BM25) search
Step 2: Reciprocal Rank Fusion — score(c) = Σ 1 / (k + rank_stream(c))
Step 3: top-K context selection

Two interchangeable backends for Step 1 (RETRIEVAL_MODE):
  legacy        — Qdrant dense search per sub-query + in-memory rank_bm25
  qdrant_hybrid — dense + sparse BM25 for all sub-queries in one Qdrant
                  batch request; no in-memory index, scales with the KB
Fusion (Step 2) is identical for both, so ranking stays comparable.
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from ..config import get_settings
from . import bm25, embeddings, vectorstore

logger = logging.getLogger(__name__)

# Decided once at startup by configure_mode(); legacy until then.
_hybrid_active = False


@lru_cache
def _executor() -> ThreadPoolExecutor:
    """One bounded pool per backend process, shared by every chat request."""
    workers = min(32, max(2, get_settings().retrieval_max_workers))
    return ThreadPoolExecutor(max_workers=workers, thread_name_prefix="retrieval")


def shutdown_executor() -> None:
    """Release retrieval threads during a graceful backend shutdown."""
    if _executor.cache_info().currsize:
        _executor().shutdown(wait=False, cancel_futures=True)
        _executor.cache_clear()


def configure_mode() -> str:
    """Activate Qdrant hybrid search only when its collection is complete.

    A missing or partially built hybrid collection would silently return
    fewer chunks (and escalate answerable questions), so it falls back to
    legacy retrieval instead. Returns the active mode."""
    global _hybrid_active
    s = get_settings()
    _hybrid_active = False
    if s.retrieval_mode != "qdrant_hybrid":
        return "legacy"
    try:
        if not vectorstore.hybrid_collection_exists():
            logger.error(
                "RETRIEVAL_MODE=qdrant_hybrid but collection %s does not exist; "
                "using legacy retrieval. Run: python -m scripts.build_hybrid_index",
                s.qdrant_hybrid_collection,
            )
            return "legacy"
        hybrid_count = vectorstore.count_points(s.qdrant_hybrid_collection)
        legacy_count = vectorstore.count_points(s.qdrant_collection)
        if hybrid_count == 0 or hybrid_count < legacy_count:
            logger.error(
                "Hybrid collection has %d chunks but the legacy collection has %d; "
                "using legacy retrieval. Run: python -m scripts.build_hybrid_index",
                hybrid_count,
                legacy_count,
            )
            return "legacy"
    except Exception:
        logger.exception("Could not verify the hybrid collection; using legacy retrieval")
        return "legacy"
    _hybrid_active = True
    logger.info("Retrieval mode: qdrant_hybrid (%d chunks)", hybrid_count)
    return "qdrant_hybrid"


def active_mode() -> str:
    return "qdrant_hybrid" if _hybrid_active else "legacy"


def _normalize_queries(queries: list[str], limit: int) -> list[str]:
    """Trim, de-duplicate, and cap untrusted LLM-generated sub-queries."""
    normalized: list[str] = []
    seen: set[str] = set()
    for query in queries:
        if not isinstance(query, str):
            continue
        clean = query.strip()
        key = clean.casefold()
        if not clean or key in seen:
            continue
        seen.add(key)
        normalized.append(clean)
        if len(normalized) >= limit:
            break
    return normalized


def _rrf_merge(streams: list[tuple[str, list[dict]]], k: int) -> dict[str, dict]:
    """Accumulate RRF scores across result streams, keyed by chunk id.

    Each stream's own score is kept under its own key (semantic_score =
    cosine similarity, bm25_score = keyword score) so a chunk found only by
    BM25 never reports its keyword score as a semantic one."""
    fused_score: dict[str, dict] = {}
    for kind, stream in streams:
        score_key = f"{kind}_score"
        for rank, chunk in enumerate(stream, start=1):
            entry = fused_score.get(chunk["id"])
            if entry is None:
                entry = {key: value for key, value in chunk.items() if key != "score"}
                entry["rrf_score"] = 0.0
                fused_score[chunk["id"]] = entry
            entry["rrf_score"] += 1.0 / (k + rank)
            score = float(chunk.get("score") or 0.0)
            entry[score_key] = max(entry.get(score_key, score), score)
    return fused_score


def _legacy_streams(queries: list[str], vectors: list[list[float]]) -> list[tuple[str, list[dict]]]:
    s = get_settings()
    bm25.sync_if_needed()
    pool = _executor()
    semantic_futs = [
        pool.submit(vectorstore.semantic_search, vector, s.search_top_n) for vector in vectors
    ]
    keyword_futs = [pool.submit(bm25.keyword_search, q, s.search_top_n) for q in queries]
    return [("semantic", f.result()) for f in semantic_futs] + [
        ("bm25", f.result()) for f in keyword_futs
    ]


def hybrid_search(queries: list[str], limit: int | None = None) -> list[dict]:
    """Run both streams for every (sub-)query, fuse with RRF, and return the
    global top `limit` chunks (default FINAL_TOP_K)."""
    s = get_settings()
    normalized_queries = _normalize_queries(
        queries, min(5, max(1, s.max_sub_queries))
    )
    if not normalized_queries:
        return []
    # One embedding call for every sub-query (cached vectors are reused).
    vectors = embeddings.embed_queries(normalized_queries)

    streams = None
    if _hybrid_active:
        try:
            streams = vectorstore.hybrid_search_streams(
                normalized_queries, vectors, s.search_top_n
            )
        except Exception:
            logger.exception("Qdrant hybrid search failed; falling back to legacy retrieval")
    if streams is None:
        streams = _legacy_streams(normalized_queries, vectors)

    fused_score = _rrf_merge(streams, s.rrf_k)
    ranked = sorted(fused_score.values(), key=lambda c: c["rrf_score"], reverse=True)
    return ranked[: limit or s.final_top_k]
