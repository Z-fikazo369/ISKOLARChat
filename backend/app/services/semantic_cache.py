"""Semantic cache — skip the full RAG pipeline for semantically similar queries.

On every new query:
  1. Embed the query (same Cohere model as document retrieval)
  2. Search the cache collection for the nearest stored query embedding
  3. If cosine similarity >= threshold → return cached response, skip pipeline
  4. If below threshold → run the full pipeline, then store the result

Cache invalidation:
  - Generated entries are ignored after a KB/prompt version change and purged
    when the knowledge base changes.
  - Admin-verified entries survive unrelated KB/prompt changes and are removed
    when the corresponding answered request is deleted.

Standalone queries are shared across users. Context-dependent follow-ups are
rewritten using conversation history before lookup so equivalent standalone
questions can reuse the shared cache.
"""

import hashlib
import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, perf_counter
from uuid import NAMESPACE_URL, UUID, uuid5

from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    MatchValue,
    PayloadSchemaType,
    PointStruct,
    QueryRequest,
    VectorParams,
)

from ..config import get_settings
from . import embeddings
from .supabase_client import get_supabase

logger = logging.getLogger(__name__)

_ANSWER_CACHE_VERSION = 2
_metrics_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cache-metrics")

# The KB version is read on every lookup/store; reuse it briefly instead of a
# Supabase round trip each time. Generated entries are also physically flushed
# on every KB change, so a few seconds of staleness cannot serve old answers
# for long. This instance's own publishes invalidate it immediately.
_KB_VERSION_TTL_SECONDS = 5.0
_kb_version_lock = threading.Lock()
_kb_version_cached: tuple[int, float] | None = None  # (version, expires_at)


def _record_event(event: str) -> None:
    _metrics_executor.submit(_record_event_sync, event)


def _record_event_sync(event: str) -> None:
    try:
        get_supabase().rpc(
            "record_semantic_cache_event", {"p_event": event}
        ).execute()
    except Exception:
        # Cache metrics are useful for operations but must not block chat.
        logger.warning("Could not record semantic cache event=%s", event)


# ── Qdrant helpers (reuse the same client as vectorstore) ────────────────────

def _client():
    from .vectorstore import _client as qdrant_client
    return qdrant_client()


def _ensure_cache_indexes(client, collection_name: str) -> None:
    for field_name, field_schema in (
        ("query", PayloadSchemaType.KEYWORD),
        ("answer_version", PayloadSchemaType.INTEGER),
        ("verified", PayloadSchemaType.BOOL),
        ("verified_request_id", PayloadSchemaType.KEYWORD),
    ):
        try:
            client.create_payload_index(
                collection_name=collection_name,
                field_name=field_name,
                field_schema=field_schema,
            )
        except Exception as exc:
            logger.debug(
                "Semantic cache payload index creation skipped field=%s: %s",
                field_name,
                exc,
            )


def ensure_cache_collection() -> None:
    """Create the cache collection if it doesn't exist yet."""
    s = get_settings()
    if not s.semantic_cache_enabled:
        return
    name = s.semantic_cache_collection
    client = _client()
    try:
        if not client.collection_exists(name):
            client.create_collection(
                collection_name=name,
                vectors_config=VectorParams(
                    size=s.embed_dim,
                    distance=Distance.COSINE,
                ),
            )
            logger.info("Created semantic cache collection: %s", name)
    except Exception:
        logger.exception("Failed to create semantic cache collection")
        return

    _ensure_cache_indexes(client, name)


# ── Read the current KB version ──────────────────────────────────────────────

def invalidate_kb_version_cache() -> None:
    global _kb_version_cached
    with _kb_version_lock:
        _kb_version_cached = None


def _read_kb_version() -> int:
    """Read the shared knowledge-base version from Supabase (briefly cached)."""
    global _kb_version_cached
    with _kb_version_lock:
        if _kb_version_cached and _kb_version_cached[1] > monotonic():
            return _kb_version_cached[0]
    try:
        result = (
            get_supabase()
            .table("knowledge_base_state")
            .select("version")
            .eq("id", 1)
            .single()
            .execute()
        )
        version = int(result.data["version"])
        with _kb_version_lock:
            _kb_version_cached = (version, monotonic() + _KB_VERSION_TTL_SECONDS)
        return version
    except Exception:
        # If the coordination table isn't available (pre-migration, Supabase
        # hiccup), return 0 so cache entries are never considered stale and
        # the system degrades gracefully to "always cache-miss".
        logger.warning("Could not read KB version for cache; defaulting to 0")
        return 0


# ── Public API ───────────────────────────────────────────────────────────────

def lookup(query: str, query_vector: list[float] | None = None) -> dict | None:
    """Check the cache for a semantically similar query.

    Returns the cached result dict (answer, reasoning, sources, escalated,
    partial) if a hit is found above the similarity threshold AND the KB
    version matches. Returns None on miss.

    If `query_vector` is provided it is reused; otherwise the query is
    embedded here (useful when the caller already embedded for retrieval).
    """
    s = get_settings()
    if not s.semantic_cache_enabled:
        return None

    started = perf_counter()
    try:
        client = _client()
        exact_filter = Filter(
            must=[
                FieldCondition(
                    key="query",
                    match=MatchValue(value=_normalize_cache_query(query)),
                ),
            ]
        )
        exact_points, _ = client.scroll(
            collection_name=s.semantic_cache_collection,
            scroll_filter=exact_filter,
            limit=32,
            with_payload=True,
            with_vectors=False,
        )
        kb_version = _read_kb_version()
        verified_exact = next(
            (
                point for point in exact_points
                if (point.payload or {}).get("verified") is True
            ),
            None,
        )
        current_exact = next(
            (
                point for point in exact_points
                if (point.payload or {}).get("verified") is not True
                and (point.payload or {}).get("answer_version")
                == _ANSWER_CACHE_VERSION
                and (point.payload or {}).get("kb_version", -1) == kb_version
            ),
            None,
        )
        exact_point = verified_exact or current_exact
        if exact_point:
            cached_result = json.loads(
                (exact_point.payload or {}).get("result_json", "{}")
            )
            _record_event("hit")
            logger.info(
                "semantic_cache hit=exact query=%s verified=%s duration_ms=%.0f",
                query[:80],
                verified_exact is not None,
                (perf_counter() - started) * 1000,
            )
            return cached_result

        if query_vector is None:
            query_vector = embeddings.embed_query(query)

        # Nearest verified entry and nearest current generated entry in ONE
        # round trip (previously two sequential queries).
        verified_results, results = client.query_batch_points(
            collection_name=s.semantic_cache_collection,
            requests=[
                QueryRequest(
                    query=query_vector,
                    limit=1,
                    with_payload=True,
                    filter=Filter(
                        must=[
                            FieldCondition(
                                key="verified",
                                match=MatchValue(value=True),
                            )
                        ]
                    ),
                ),
                QueryRequest(
                    query=query_vector,
                    limit=1,
                    with_payload=True,
                    filter=Filter(
                        must=[
                            FieldCondition(
                                key="answer_version",
                                match=MatchValue(value=_ANSWER_CACHE_VERSION),
                            )
                        ],
                        must_not=[
                            FieldCondition(
                                key="verified",
                                match=MatchValue(value=True),
                            )
                        ],
                    ),
                ),
            ],
        )
        if (
            verified_results.points
            and verified_results.points[0].score is not None
            and verified_results.points[0].score >= s.semantic_cache_threshold
        ):
            point = verified_results.points[0]
            cached_result = json.loads(
                (point.payload or {}).get("result_json", "{}")
            )
            _record_event("hit")
            logger.info(
                "semantic_cache hit=verified query=%s matched=%s score=%.4f",
                query[:80],
                (point.payload or {}).get("query", "?")[:80],
                point.score,
            )
            return cached_result

        if not results.points:
            _record_event("miss")
            logger.debug("semantic_cache miss=empty query=%s", query[:80])
            return None

        point = results.points[0]
        score = point.score
        payload = point.payload or {}

        # Stale KB version → miss (knowledge base changed since this was cached)
        cached_version = payload.get("kb_version", -1)
        if cached_version != kb_version:
            _record_event("miss")
            logger.info(
                "semantic_cache miss=stale_version query=%s score=%.4f "
                "cached_v=%s current_v=%s duration_ms=%.0f",
                query[:80], score, cached_version, kb_version,
                (perf_counter() - started) * 1000,
            )
            return None

        # Below similarity threshold → miss
        if score < s.semantic_cache_threshold:
            _record_event("miss")
            logger.info(
                "semantic_cache miss=below_threshold query=%s score=%.4f "
                "threshold=%.2f duration_ms=%.0f",
                query[:80], score, s.semantic_cache_threshold,
                (perf_counter() - started) * 1000,
            )
            return None

        # Cache hit!
        cached_result = json.loads(payload.get("result_json", "{}"))
        _record_event("hit")
        logger.info(
            "semantic_cache hit query=%s matched=%s score=%.4f duration_ms=%.0f",
            query[:80],
            payload.get("query", "?")[:80],
            score,
            (perf_counter() - started) * 1000,
        )
        return cached_result

    except Exception:
        # Cache failures must never break the main pipeline.
        logger.exception("semantic_cache lookup failed; treating as miss")
        _record_event("miss")
        return None


def lookup_exact(query: str) -> dict | None:
    """Read only an exact cached query; useful while waiting on an in-flight request."""
    s = get_settings()
    if not s.semantic_cache_enabled:
        return None
    try:
        points, _ = _client().scroll(
            collection_name=s.semantic_cache_collection,
            scroll_filter=Filter(
                must=[
                    FieldCondition(
                        key="query",
                        match=MatchValue(value=_normalize_cache_query(query)),
                    ),
                ]
            ),
            limit=32,
            with_payload=True,
            with_vectors=False,
        )
        if not points:
            return None
        verified_point = next(
            (
                point for point in points
                if (point.payload or {}).get("verified") is True
            ),
            None,
        )
        kb_version = None if verified_point else _read_kb_version()
        point = verified_point or next(
            (
                candidate for candidate in points
                if (candidate.payload or {}).get("verified") is not True
                and (candidate.payload or {}).get("answer_version")
                == _ANSWER_CACHE_VERSION
                and (candidate.payload or {}).get("kb_version", -1)
                == kb_version
            ),
            None,
        )
        if point is None:
            return None
        payload = point.payload or {}
        result = json.loads(payload.get("result_json", "{}"))
        _record_event("hit")
        logger.info("semantic_cache hit=exact query=%s", query[:80])
        return result
    except Exception:
        logger.exception("Exact semantic cache lookup failed")
        return None


def cache_lock_key(query: str) -> str:
    """Stable, content-free key for coordinating identical requests."""
    normalized = _normalize_cache_query(query)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _normalize_cache_query(query: str) -> str:
    return " ".join(query.casefold().split())


def claim_request_lock(
    cache_key: str, owner_token: UUID, lease_seconds: int = 300
) -> bool:
    result = get_supabase().rpc(
        "claim_semantic_cache_lock",
        {
            "p_cache_key": cache_key,
            "p_owner_token": str(owner_token),
            "p_lease_seconds": lease_seconds,
        },
    ).execute()
    data = result.data
    if isinstance(data, list):
        data = data[0] if data else False
    if isinstance(data, dict):
        data = data.get("claim_semantic_cache_lock", False)
    return bool(data)


def release_request_lock(cache_key: str, owner_token: UUID) -> None:
    get_supabase().rpc(
        "release_semantic_cache_lock",
        {
            "p_cache_key": cache_key,
            "p_owner_token": str(owner_token),
        },
    ).execute()


def store(
    query: str,
    query_vector: list[float] | None,
    result: dict,
    *,
    verified: bool = False,
    request_id: str | None = None,
) -> None:
    """Store a query + result in the cache for future similar queries.

    `result` should contain: answer, reasoning, sources, escalated, partial.
    """
    s = get_settings()
    if not s.semantic_cache_enabled:
        return
    if verified and not request_id:
        raise ValueError("request_id is required for an admin-verified cache entry")

    try:
        if query_vector is None:
            query_vector = embeddings.embed_query(query)

        kb_version = _read_kb_version()

        # Serialize only the fields the cache consumer needs.
        result_json = json.dumps({
            "answer": result.get("answer", ""),
            "reasoning": result.get("reasoning", ""),
            "sources": result.get("sources", []),
            "escalated": result.get("escalated", False),
            "partial": result.get("partial", False),
        })

        point_id = (
            f"iskolarchat-verified-cache:{request_id}"
            if verified
            else f"iskolarchat-cache:{_ANSWER_CACHE_VERSION}:{cache_lock_key(query)}"
        )
        payload = {
            "query": _normalize_cache_query(query),
            "result_json": result_json,
            "kb_version": kb_version,
            "answer_version": _ANSWER_CACHE_VERSION,
            "verified": verified,
        }
        if verified:
            payload["verified_request_id"] = request_id

        point = PointStruct(
            id=str(uuid5(NAMESPACE_URL, point_id)),
            vector=query_vector,
            payload=payload,
        )

        _client().upsert(
            collection_name=s.semantic_cache_collection,
            points=[point],
        )
        _record_event("store")
        logger.info(
            "semantic_cache stored query=%s kb_version=%d",
            query[:80], kb_version,
        )

    except Exception:
        # Cache write failures are non-critical — the answer was already
        # returned to the user; we just won't speed up the next similar query.
        logger.exception("semantic_cache store failed")


def remove_verified_answer(request_id: str) -> None:
    """Remove a verified answer from the shared cache before deleting its row."""
    s = get_settings()
    if not s.semantic_cache_enabled:
        return
    client = _client()
    if client.collection_exists(s.semantic_cache_collection):
        client.delete(
            collection_name=s.semantic_cache_collection,
            points_selector=Filter(
                must=[
                    FieldCondition(
                        key="verified_request_id",
                        match=MatchValue(value=request_id),
                    )
                ]
            ),
        )


def flush(raise_on_error: bool = False) -> None:
    """Delete generated entries while retaining admin-verified answers.

    Called when the knowledge base changes (document ingest/delete, HITL
    answer ingest) to prevent stale generated answers from being served.
    Admin-verified answers remain valid until that request is deleted or
    re-resolved, and are therefore preserved across unrelated KB changes.
    """
    s = get_settings()
    if not s.semantic_cache_enabled and not raise_on_error:
        return

    try:
        name = s.semantic_cache_collection
        client = _client()
        if client.collection_exists(name):
            client.delete(
                collection_name=name,
                points_selector=Filter(
                    must_not=[
                        FieldCondition(
                            key="verified",
                            match=MatchValue(value=True),
                        )
                    ]
                ),
            )
        logger.info("semantic_cache flushed generated entries")
    except Exception:
        logger.exception("semantic_cache flush failed")
        if raise_on_error:
            raise


def get_cache_metrics() -> dict:
    """Return shared event counters and the current Qdrant entry count."""
    s = get_settings()
    row = (
        get_supabase()
        .table("semantic_cache_metrics")
        .select("hits, misses, stores, updated_at")
        .eq("id", 1)
        .single()
        .execute()
    )
    metrics = row.data
    if not metrics:
        raise RuntimeError("Semantic cache metrics row is missing")
    client = _client()
    entries = (
        client.count(collection_name=s.semantic_cache_collection, exact=True).count
        if client.collection_exists(s.semantic_cache_collection)
        else 0
    )
    total_lookups = int(metrics["hits"]) + int(metrics["misses"])
    return {
        **metrics,
        "entries": entries,
        "hit_rate_percent": (
            round(int(metrics["hits"]) * 100 / total_lookups, 1)
            if total_lookups
            else 0.0
        ),
        "enabled": s.semantic_cache_enabled,
    }


def reset_cache_metrics() -> None:
    get_supabase().rpc("reset_semantic_cache_metrics").execute()
