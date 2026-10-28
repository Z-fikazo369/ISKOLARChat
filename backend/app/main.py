import asyncio
import logging
from contextlib import asynccontextmanager
from contextlib import suppress

import anyio.to_thread
from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware

from .config import (
    get_settings,
    invalid_feature_settings,
    invalid_security_settings,
    missing_required_settings,
)
from .routers import (
    admin_applications,
    cache_admin,
    chat,
    compare,
    documents,
    hitl,
)
from .services import bm25, retrieval, vectorstore
from .services.semantic_cache import ensure_cache_collection
from .services.supabase_client import get_supabase
from .workers.document_ingestion import run_document_worker

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

_WARMUP_RETRY_MAX_SECONDS = 60.0


def _warm_dependencies() -> None:
    """Synchronous dependency warm-up — run off the event loop (below)."""
    # Lightweight read verifies Supabase/PostgREST without changing data.
    get_supabase().table("profiles").select("id").limit(1).execute()
    vectorstore.ensure_collection()
    ensure_cache_collection()
    if retrieval.configure_mode() == "legacy":
        # Only legacy retrieval needs the in-memory keyword index.
        bm25.sync_if_needed(force=True)
        logger.info("BM25 index ready")


async def _warm_until_ready(app: FastAPI) -> None:
    """Retry warm-up in the background so a dependency that is briefly down at
    boot doesn't leave the instance permanently not-ready."""
    delay = 5.0
    while True:
        await asyncio.sleep(delay)
        try:
            await asyncio.to_thread(_warm_dependencies)
        except Exception:
            logger.exception("Dependency warm-up retry failed; retrying in %.0fs", delay)
            delay = min(delay * 2, _WARMUP_RETRY_MAX_SECONDS)
            continue
        app.state.dependencies_ready = True
        logger.info("Dependency warm-up succeeded after retry")
        return


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    # Sync routes (chat streams, admin actions) run in this thread pool, and
    # each streaming answer holds a thread until it finishes.
    anyio.to_thread.current_default_thread_limiter().total_tokens = max(
        40, settings.threadpool_max_workers
    )
    missing = missing_required_settings(settings)
    invalid = invalid_security_settings(settings) + invalid_feature_settings(settings)
    app.state.configuration_ready = not missing and not invalid
    app.state.dependencies_ready = False
    app.state.document_worker_task = None
    if missing:
        logger.error("Missing required configuration: %s", ", ".join(missing))
    if invalid:
        logger.error("Invalid configuration: %s", ", ".join(invalid))

    warmup_task = None
    try:
        # These are blocking network calls (plus a full BM25 scroll-rebuild in
        # legacy mode) — running them directly on the event loop would freeze
        # every request for the whole duration, so push them to a worker thread.
        await asyncio.to_thread(_warm_dependencies)
        app.state.dependencies_ready = True
    except Exception:
        logger.exception("Startup warm-up failed — retrying in the background")
        warmup_task = asyncio.create_task(_warm_until_ready(app), name="dependency-warmup")

    worker_task = None
    if settings.document_worker_enabled:
        worker_task = asyncio.create_task(
            run_document_worker(), name="document-ingestion-worker"
        )
        app.state.document_worker_task = worker_task
    try:
        yield
    finally:
        app.state.dependencies_ready = False
        for task in (warmup_task, worker_task):
            if task:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        retrieval.shutdown_executor()


_settings = get_settings()
app = FastAPI(
    title="ISKOLARChat RAG API",
    lifespan=lifespan,
    docs_url="/docs" if _settings.api_docs_enabled else None,
    redoc_url="/redoc" if _settings.api_docs_enabled else None,
    openapi_url="/openapi.json" if _settings.api_docs_enabled else None,
)

app.add_middleware(
    CORSMiddleware,
    # Fail closed if a wildcard slips into configuration. Readiness also reports
    # the invalid setting, but the middleware must not become permissive first.
    allow_origins=[] if "*" in _settings.cors_origins else _settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)

app.include_router(chat.router)
app.include_router(cache_admin.router)
if _settings.compare_endpoint_enabled:
    app.include_router(compare.router)
app.include_router(documents.router)
app.include_router(hitl.router)
app.include_router(admin_applications.router)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.get("/api/health/ready")
def readiness(request: Request, response: Response) -> dict:
    """Deployment readiness without exposing keys or dependency error details."""
    settings = get_settings()
    worker_task = getattr(request.app.state, "document_worker_task", None)
    checks = {
        "configuration": bool(
            getattr(request.app.state, "configuration_ready", False)
        ),
        "dependencies": bool(
            getattr(request.app.state, "dependencies_ready", False)
        ),
        "document_worker": (
            not settings.document_worker_enabled
            or (worker_task is not None and not worker_task.done())
        ),
    }
    ready = all(checks.values())
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {
        "status": "ready" if ready else "not_ready",
        "checks": checks,
        # Confirms which retrieval backend is serving after a switch/rollback.
        "retrieval_mode": retrieval.active_mode(),
        "relevance_grader": settings.relevance_grader,
    }
