"""Knowledge-base change notification.

Call publish_change() after ANY chunk upsert/delete (document ingest or
delete, HITL answer ingest or delete). It keeps every backend instance and
the semantic cache consistent with Qdrant.
"""

import logging

from . import bm25, retrieval, semantic_cache
from .supabase_client import get_supabase

logger = logging.getLogger(__name__)


def _rpc_version(data) -> int:
    if isinstance(data, list):
        data = data[0] if data else None
    if isinstance(data, dict):
        data = data.get("version")
    if data is None:
        raise RuntimeError("Knowledge-version function returned no value")
    return int(data)


def publish_change() -> int | None:
    """Bump the shared version, refresh this instance's keyword index (legacy
    retrieval only), and flush generated cache answers.

    The version is bumped BEFORE the local rebuild: if another instance
    publishes while this one is rebuilding, this index stays marked older than
    the shared version and the next sync picks the other change up.

    Returns the new version, or None if the bump failed (other instances then
    catch up on their periodic BM25 self-heal; cached generated answers are
    still flushed). Raises only if the local rebuild itself fails."""
    version = None
    try:
        version = _rpc_version(
            get_supabase().rpc("bump_knowledge_base_version").execute().data
        )
    except Exception:
        logger.exception(
            "Could not bump the shared knowledge-base version; other instances "
            "will resynchronize on their periodic self-heal"
        )

    try:
        if retrieval.active_mode() == "legacy":
            bm25.rebuild_index(shared_version=version)
    finally:
        # Flush AFTER the rebuild so no answer computed from the old index is
        # stored under the new version. Generated answers may now be stale or
        # incomplete. flush() never raises.
        semantic_cache.invalidate_kb_version_cache()
        semantic_cache.flush()
    return version
