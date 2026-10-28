import logging

from fastapi import APIRouter, Depends, HTTPException

from ..deps.auth import require_admin
from ..services.semantic_cache import flush as flush_cache
from ..services.semantic_cache import get_cache_metrics, reset_cache_metrics

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/admin/cache", tags=["admin-cache"])


@router.get("")
def cache_stats(_admin: dict = Depends(require_admin)) -> dict:
    try:
        return get_cache_metrics()
    except Exception as exc:
        logger.exception("Could not read semantic cache metrics")
        raise HTTPException(
            503,
            "Cache statistics are unavailable. Check the database migration and cache service.",
        ) from exc


@router.delete("")
def clear_cache(_admin: dict = Depends(require_admin)) -> dict:
    try:
        flush_cache(raise_on_error=True)
        reset_cache_metrics()
        return {"status": "cleared"}
    except Exception as exc:
        logger.exception("Could not clear semantic cache")
        raise HTTPException(
            503, "The semantic cache could not be cleared completely. Please retry."
        ) from exc
