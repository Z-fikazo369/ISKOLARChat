"""Phase 2 Step 5 — Vector Indexing (Qdrant Cloud).

Two chunk collections:
  legacy (QDRANT_COLLECTION)        — one unnamed dense vector per chunk. Always
                                      written; source of truth and rollback.
  hybrid (QDRANT_HYBRID_COLLECTION) — named "dense" + sparse "bm25" vectors for
                                      RETRIEVAL_MODE=qdrant_hybrid. Written only
                                      once it exists (built by
                                      scripts/build_hybrid_index.py).
"""

import logging
import uuid
from functools import lru_cache

from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    FilterSelector,
    MatchValue,
    Modifier,
    PayloadSchemaType,
    PointStruct,
    QueryRequest,
    SparseVectorParams,
    VectorParams,
)

from ..config import get_settings
from . import sparse

logger = logging.getLogger(__name__)

DENSE_VECTOR = "dense"
SPARSE_VECTOR = "bm25"
_UPSERT_BATCH = 128


@lru_cache
def _client() -> QdrantClient:
    s = get_settings()
    return QdrantClient(url=s.qdrant_url, api_key=s.qdrant_api_key, timeout=30)


def ensure_collection() -> None:
    s = get_settings()
    if not _client().collection_exists(s.qdrant_collection):
        _client().create_collection(
            collection_name=s.qdrant_collection,
            vectors_config=VectorParams(size=s.embed_dim, distance=Distance.COSINE),
        )
    _ensure_document_id_index(s.qdrant_collection)


def ensure_hybrid_collection(recreate: bool = False) -> None:
    s = get_settings()
    name = s.qdrant_hybrid_collection
    if recreate and _client().collection_exists(name):
        _client().delete_collection(name)
    if not _client().collection_exists(name):
        _client().create_collection(
            collection_name=name,
            vectors_config={
                DENSE_VECTOR: VectorParams(size=s.embed_dim, distance=Distance.COSINE)
            },
            sparse_vectors_config={
                SPARSE_VECTOR: SparseVectorParams(modifier=Modifier.IDF)
            },
        )
    _ensure_document_id_index(name)


def hybrid_collection_exists() -> bool:
    return _client().collection_exists(get_settings().qdrant_hybrid_collection)


def count_points(collection_name: str) -> int:
    return _client().count(collection_name=collection_name, exact=True).count


def _ensure_document_id_index(collection_name: str) -> None:
    """delete_document_chunks() filters on the document_id payload key, which
    Qdrant only allows once that key has a payload index. Creating it is
    idempotent — a second call just no-ops."""
    try:
        _client().create_payload_index(
            collection_name=collection_name,
            field_name="document_id",
            field_schema=PayloadSchemaType.KEYWORD,
        )
    except Exception as exc:
        # Usually "already indexed" — but log it so an auth/quota/network
        # failure is diagnosable instead of silently missing.
        logger.debug("Payload index creation skipped: %s", exc)


# Deterministic point ids: the same (document_id, chunk_index) always maps to
# the same point, so re-ingesting a document is a true upsert (overwrite)
# instead of piling up duplicate chunks under fresh random ids.
def _point_id(chunk: dict) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"iskolarchat:{chunk['document_id']}:{chunk['chunk_index']}"))


def hybrid_point(point_id: str, dense: list[float], payload: dict) -> PointStruct:
    return PointStruct(
        id=point_id,
        vector={
            DENSE_VECTOR: dense,
            SPARSE_VECTOR: sparse.document_vector(payload.get("text", "")),
        },
        payload=payload,
    )


def upsert_hybrid_points(points: list[PointStruct]) -> None:
    name = get_settings().qdrant_hybrid_collection
    for i in range(0, len(points), _UPSERT_BATCH):
        _client().upsert(collection_name=name, points=points[i : i + _UPSERT_BATCH])


def _hybrid_writes_enabled() -> bool:
    """Write to the hybrid collection only once it has been built, so ingest
    never creates a partial collection that hybrid retrieval would trust."""
    s = get_settings()
    if not (s.hybrid_dual_write or s.retrieval_mode == "qdrant_hybrid"):
        return False
    return hybrid_collection_exists()


def _write_hybrid(action, description: str) -> None:
    """Hybrid writes are required when hybrid retrieval is configured, and
    best-effort otherwise (the build script can always resynchronize)."""
    try:
        if _hybrid_writes_enabled():
            action()
    except Exception:
        if get_settings().retrieval_mode == "qdrant_hybrid":
            raise
        logger.exception(
            "Hybrid collection %s failed; legacy retrieval is unaffected. "
            "Re-run scripts/build_hybrid_index.py before enabling qdrant_hybrid.",
            description,
        )


def upsert_chunks(chunks: list[dict], vectors: list[list[float]]) -> None:
    """chunks: [{text, document_id, source, page, chunk_index}]"""
    s = get_settings()
    # strict=True: if the embedding provider ever returned fewer vectors than
    # texts, silently truncating here would drop chunks while the documents
    # table still reports the full chunk_count — make it a loud error instead.
    points = [
        PointStruct(id=_point_id(chunk), vector=vec, payload=chunk)
        for chunk, vec in zip(chunks, vectors, strict=True)
    ]
    # Batched — a large document in a single upsert can exceed Qdrant Cloud's
    # request payload limit and fail after the embeddings were already paid for.
    for i in range(0, len(points), _UPSERT_BATCH):
        _client().upsert(collection_name=s.qdrant_collection, points=points[i : i + _UPSERT_BATCH])

    _write_hybrid(
        lambda: upsert_hybrid_points(
            [hybrid_point(p.id, p.vector, p.payload) for p in points]
        ),
        "upsert",
    )


def semantic_search(query_vector: list[float], limit: int) -> list[dict]:
    """Returns [{id, score, text, ...payload}] ordered by similarity."""
    s = get_settings()
    res = _client().query_points(
        collection_name=s.qdrant_collection,
        query=query_vector,
        limit=limit,
        with_payload=True,
    )
    return [{"id": str(p.id), "score": p.score, **(p.payload or {})} for p in res.points]


def hybrid_search_streams(
    queries: list[str], dense_vectors: list[list[float]], limit: int
) -> list[tuple[str, list[dict]]]:
    """Dense and sparse (BM25) searches for every query in ONE Qdrant request.

    Returns [(stream_kind, results)] with stream_kind "semantic" or "bm25";
    the caller fuses the streams with RRF."""
    kinds: list[str] = []
    requests: list[QueryRequest] = []
    for query, dense in zip(queries, dense_vectors, strict=True):
        kinds.append("semantic")
        requests.append(
            QueryRequest(query=dense, using=DENSE_VECTOR, limit=limit, with_payload=True)
        )
        sparse_query = sparse.query_vector(query)
        if sparse_query.indices:  # punctuation-only queries have no terms
            kinds.append("bm25")
            requests.append(
                QueryRequest(
                    query=sparse_query, using=SPARSE_VECTOR, limit=limit, with_payload=True
                )
            )
    responses = _client().query_batch_points(
        collection_name=get_settings().qdrant_hybrid_collection,
        requests=requests,
    )
    return [
        (kind, [{"id": str(p.id), "score": p.score, **(p.payload or {})} for p in response.points])
        for kind, response in zip(kinds, responses, strict=True)
    ]


def scroll_all_chunks(with_vectors: bool = False) -> list[dict]:
    """Fetch every legacy chunk payload (BM25 index, hybrid index build)."""
    s = get_settings()
    out: list[dict] = []
    offset = None
    while True:
        points, offset = _client().scroll(
            collection_name=s.qdrant_collection,
            limit=256,
            offset=offset,
            with_payload=True,
            with_vectors=with_vectors,
        )
        for p in points:
            chunk = {"id": str(p.id), **(p.payload or {})}
            if with_vectors:
                chunk["_vector"] = p.vector
            out.append(chunk)
        if offset is None:
            break
    return out


def _delete_by_document(collection_name: str, document_id: str) -> None:
    _ensure_document_id_index(collection_name)
    _client().delete(
        collection_name=collection_name,
        points_selector=FilterSelector(
            filter=Filter(
                must=[FieldCondition(key="document_id", match=MatchValue(value=document_id))]
            )
        ),
    )


def delete_document_chunks(document_id: str) -> None:
    s = get_settings()
    _delete_by_document(s.qdrant_collection, document_id)
    _write_hybrid(
        lambda: _delete_by_document(s.qdrant_hybrid_collection, document_id),
        "delete",
    )
