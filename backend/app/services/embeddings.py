"""Phase 2 Step 4 — Embedding Generation (Cohere Embed v3)."""

import threading
from collections import OrderedDict
from functools import lru_cache

import cohere

from ..config import get_settings

# In-process LRU of query embeddings: repeated questions and sub-queries that
# equal the cache query skip the provider call entirely.
_QUERY_CACHE_SIZE = 512
_query_cache: OrderedDict[str, list[float]] = OrderedDict()
_query_cache_lock = threading.Lock()


@lru_cache
def _client() -> cohere.Client:
    # Explicit timeout — the SDK default is 300s; retrieval must fail fast
    # instead of pinning a worker when Cohere is degraded.
    return cohere.Client(api_key=get_settings().cohere_api_key, timeout=60)


def embed_documents(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    s = get_settings()
    out: list[list[float]] = []
    # Cohere caps batch size at 96 texts per request
    for i in range(0, len(texts), 96):
        resp = _client().embed(
            texts=texts[i : i + 96],
            model=s.embed_model,
            input_type="search_document",
        )
        out.extend(resp.embeddings)
    return out


def _cached_query(text: str) -> list[float] | None:
    with _query_cache_lock:
        vector = _query_cache.get(text)
        if vector is not None:
            _query_cache.move_to_end(text)
        return vector


def _remember_query(text: str, vector: list[float]) -> None:
    with _query_cache_lock:
        _query_cache[text] = vector
        _query_cache.move_to_end(text)
        while len(_query_cache) > _QUERY_CACHE_SIZE:
            _query_cache.popitem(last=False)


def embed_queries(texts: list[str]) -> list[list[float]]:
    """Embed several search queries with ONE provider call (instead of one
    call per sub-query), reusing cached vectors where available."""
    found: dict[str, list[float]] = {}
    missing: list[str] = []
    for text in texts:
        if text in found or text in missing:
            continue
        vector = _cached_query(text)
        if vector is None:
            missing.append(text)
        else:
            found[text] = vector
    if missing:
        resp = _client().embed(
            texts=missing,
            model=get_settings().embed_model,
            input_type="search_query",
        )
        for text, vector in zip(missing, resp.embeddings, strict=True):
            _remember_query(text, vector)
            found[text] = vector
    return [found[text] for text in texts]


def embed_query(text: str) -> list[float]:
    return embed_queries([text])[0]


def _clear_query_cache() -> None:
    with _query_cache_lock:
        _query_cache.clear()


# Same API as the previous functools.lru_cache version.
embed_query.cache_clear = _clear_query_cache
