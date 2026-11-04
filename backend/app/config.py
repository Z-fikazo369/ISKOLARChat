import os
from functools import lru_cache

from dotenv import load_dotenv

load_dotenv()


def _env_bool(name: str, default: str) -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


class Settings:
    environment: str = os.getenv("APP_ENV", "development").strip().lower()

    # Supabase
    supabase_url: str = os.getenv("SUPABASE_URL", "")
    supabase_service_role_key: str = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")

    # Auth. Local JWT verification skips the Supabase Auth round trip on every
    # request. Tokens signed with the project's asymmetric keys are checked
    # against its public JWKS; legacy HS256 tokens need SUPABASE_JWT_SECRET.
    # When local verification is unavailable, the remote check is used instead.
    # Trade-off: a revoked session stays valid until its token expires.
    auth_local_jwt: bool = _env_bool("AUTH_LOCAL_JWT", "false")
    supabase_jwt_secret: str = os.getenv("SUPABASE_JWT_SECRET", "")
    # Seconds a user's role/name is reused before re-reading `profiles`.
    # 0 = read on every request. A demoted admin keeps access up to this long.
    auth_profile_cache_seconds: float = float(os.getenv("AUTH_PROFILE_CACHE_SECONDS", "0"))

    # Qdrant Cloud
    qdrant_url: str = os.getenv("QDRANT_URL", "")
    qdrant_api_key: str = os.getenv("QDRANT_API_KEY", "")
    qdrant_collection: str = os.getenv("QDRANT_COLLECTION", "iskolarchat_chunks")
    # Dense + sparse (BM25) collection used by RETRIEVAL_MODE=qdrant_hybrid.
    # Built from the legacy collection by scripts/build_hybrid_index.py; the
    # legacy collection is never modified by that script and stays the rollback.
    qdrant_hybrid_collection: str = os.getenv(
        "QDRANT_HYBRID_COLLECTION", "iskolarchat_chunks_hybrid"
    )
    # Keep the hybrid collection in sync with ingest/delete once it exists, so
    # switching RETRIEVAL_MODE in either direction never serves stale chunks.
    hybrid_dual_write: bool = _env_bool("QDRANT_HYBRID_DUAL_WRITE", "true")

    # Cohere Embed v3 (1024-dim)
    cohere_api_key: str = os.getenv("COHERE_API_KEY", "")
    embed_model: str = os.getenv("EMBED_MODEL", "embed-english-v3.0")
    embed_dim: int = int(os.getenv("EMBED_DIM", "1024"))

    # Main OpenAI-compatible LLM: answer generation and image questions.
    llm_base_url: str = os.getenv(
        "LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"
    )
    llm_api_key: str = os.getenv("LLM_API_KEY", "")
    llm_model: str = os.getenv("LLM_MODEL", "gemini-2.5-flash")
    llm_max_concurrent_requests: int = int(os.getenv("LLM_MAX_CONCURRENT_REQUESTS", "6"))
    llm_queue_timeout_seconds: float = float(os.getenv("LLM_QUEUE_TIMEOUT_SECONDS", "30"))
    llm_request_timeout_seconds: float = float(os.getenv("LLM_REQUEST_TIMEOUT_SECONDS", "120"))
    # Comma-separated models on the same provider, tried in order when the
    # requested model is overloaded (5xx after one retry) or out of quota (429).
    # Pick models that accept the configured reasoning efforts. Empty = none.
    llm_fallback_models: list = [
        m.strip() for m in os.getenv("LLM_FALLBACK_MODELS", "").split(",") if m.strip()
    ]
    # Reasoning effort for the student-facing answer. Empty = provider default.
    # "none" disables thinking (OpenRouter/Gemini), which removes the long
    # silent wait before the first streamed word on reasoning models.
    llm_answer_effort: str | None = os.getenv("LLM_ANSWER_EFFORT", "").strip() or None

    # Fast lane: intent/follow-up rewrite/decomposition and LLM grading. These
    # calls get their own concurrency slots so they never queue behind long
    # streaming answers. Empty model = LLM_MODEL (same provider/base URL).
    llm_fast_model: str = os.getenv("LLM_FAST_MODEL", "").strip() or llm_model
    # Reasoning effort sent with classify calls: low/medium/high, or "none" to
    # disable thinking. Empty = omit (provider default).
    llm_fast_effort: str | None = os.getenv("LLM_FAST_EFFORT", "low").strip() or None
    llm_fast_max_concurrent_requests: int = int(
        os.getenv("LLM_FAST_MAX_CONCURRENT_REQUESTS", "6")
    )
    llm_grader_model: str = os.getenv("LLM_GRADER_MODEL", "").strip() or llm_model
    llm_grader_effort: str | None = os.getenv("LLM_GRADER_EFFORT", "medium").strip() or None
    # Retained alias for diagnostics/API responses.
    grader_model: str = llm_grader_model

    # Moondream (optional — image captioning, and fallback for image questions
    # when the vision model call fails). Empty key = skipped.
    moondream_api_key: str = os.getenv("MOONDREAM_API_KEY", "")

    # Vision model for student-attached images (document photos, memos, etc.).
    # Always the main LLM; Moondream is only a fallback when this call fails.
    vision_model: str = llm_model

    # Retrieval parameters
    chunk_size_words: int = int(os.getenv("CHUNK_SIZE_WORDS", "350"))
    chunk_overlap_words: int = int(os.getenv("CHUNK_OVERLAP_WORDS", "80"))
    search_top_n: int = int(os.getenv("SEARCH_TOP_N", "10"))      # per stream, per sub-query
    rrf_k: int = 60                                               # RRF smoothing constant (k=60)
    final_top_k: int = int(os.getenv("FINAL_TOP_K", "8"))         # chunks passed to the agent
    relevance_threshold: float = float(os.getenv("RELEVANCE_THRESHOLD", "0.5"))
    min_relevant_chunks: int = int(os.getenv("MIN_RELEVANT_CHUNKS", "1"))
    max_sub_queries: int = int(os.getenv("MAX_SUB_QUERIES", "3"))
    retrieval_max_workers: int = int(os.getenv("RETRIEVAL_MAX_WORKERS", "8"))

    # legacy        = Qdrant dense search + in-memory BM25 (rank_bm25), fused here
    # qdrant_hybrid = dense + sparse BM25 in ONE Qdrant batch request, fused here
    # Falls back to legacy automatically if the hybrid collection is missing,
    # incomplete, or a hybrid query fails.
    retrieval_mode: str = os.getenv("RETRIEVAL_MODE", "legacy").strip().lower()

    # Relevance grading G(ci):
    # llm    = LLM grader scores each chunk (original behavior)
    # rerank = Cohere Rerank scores; chunks >= RERANK_THRESHOLD pass
    # hybrid = rerank; LLM grader only when the top rerank score is borderline
    # Rerank thresholds are NOT on the LLM grader's scale and must be calibrated
    # on the eval set before switching.
    relevance_grader: str = os.getenv("RELEVANCE_GRADER", "llm").strip().lower()
    rerank_model: str = os.getenv("RERANK_MODEL", "rerank-v3.5")
    rerank_candidates: int = int(os.getenv("RERANK_CANDIDATES", "20"))
    rerank_threshold: float = float(os.getenv("RERANK_THRESHOLD", "0.3"))
    rerank_confident_score: float = float(os.getenv("RERANK_CONFIDENT_SCORE", "0.7"))
    rerank_floor_score: float = float(os.getenv("RERANK_FLOOR_SCORE", "0.05"))

    # Shared rate limiting is safe across multiple backend instances. If the
    # database RPC is temporarily unavailable, the backend falls back locally.
    rate_limit_backend: str = os.getenv("RATE_LIMIT_BACKEND", "supabase").strip().lower()

    # Per-account limits. Sign-up is open to any Google account, so these caps
    # (not account approval) keep usage and provider cost bounded. A daily cap
    # of 0 disables it. Admins are exempt from daily caps.
    chat_limit_per_minute: int = int(os.getenv("CHAT_LIMIT_PER_MINUTE", "15"))
    chat_limit_per_day: int = int(os.getenv("CHAT_LIMIT_PER_DAY", "50"))
    file_limit_per_minute: int = int(os.getenv("FILE_LIMIT_PER_MINUTE", "6"))
    file_limit_per_day: int = int(os.getenv("FILE_LIMIT_PER_DAY", "10"))
    escalate_limit_per_day: int = int(os.getenv("ESCALATE_LIMIT_PER_DAY", "10"))

    # Threads available to sync routes. Every streaming answer holds one for
    # its whole duration, so this caps concurrent chats per instance
    # (Starlette's default is 40).
    threadpool_max_workers: int = int(os.getenv("THREADPOOL_MAX_WORKERS", "100"))

    # Durable document-ingestion worker. Each backend instance may run one;
    # Supabase atomically assigns a job to only one worker.
    document_worker_enabled: bool = _env_bool("DOCUMENT_WORKER_ENABLED", "true")
    document_worker_poll_seconds: float = float(os.getenv("DOCUMENT_WORKER_POLL_SECONDS", "2"))
    document_job_stale_seconds: int = int(os.getenv("DOCUMENT_JOB_STALE_SECONDS", "900"))
    document_job_max_attempts: int = int(os.getenv("DOCUMENT_JOB_MAX_ATTEMPTS", "3"))

    # How often an instance checks whether another instance changed Qdrant and
    # its local BM25 keyword index needs rebuilding (legacy retrieval only).
    bm25_sync_interval_seconds: float = float(os.getenv("BM25_SYNC_INTERVAL_SECONDS", "30"))

    # Semantic cache — skip the full RAG pipeline for similar repeat queries.
    # Threshold is cosine similarity (0.0-1.0); higher = stricter matching.
    semantic_cache_enabled: bool = _env_bool("SEMANTIC_CACHE_ENABLED", "true")
    semantic_cache_threshold: float = float(os.getenv("SEMANTIC_CACHE_THRESHOLD", "0.93"))
    semantic_cache_collection: str = os.getenv("SEMANTIC_CACHE_COLLECTION", "iskolarchat_cache")
    # Max time a request waits for an identical in-flight question before it
    # computes the answer itself, and how long a cache-fill lock lives if its
    # owner crashes.
    semantic_cache_lock_wait_seconds: float = float(
        os.getenv("SEMANTIC_CACHE_LOCK_WAIT_SECONDS", "8")
    )
    semantic_cache_lock_lease_seconds: int = int(
        os.getenv("SEMANTIC_CACHE_LOCK_LEASE_SECONDS", "120")
    )

    # The comparison route returns full retrieval traces and performs several
    # provider calls. Keep it off unless explicitly enabled for a controlled demo.
    compare_endpoint_enabled: bool = _env_bool("COMPARE_ENDPOINT_ENABLED", "false")

    # Public API docs are useful locally but unnecessary production surface.
    api_docs_enabled: bool = _env_bool(
        "API_DOCS_ENABLED", "false" if environment == "production" else "true"
    )

    # strip() so "https://a.com, https://b.com" doesn't yield a leading-space
    # origin that silently never matches the browser's Origin header
    cors_origins: list = [
        o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()
    ]


@lru_cache
def get_settings() -> Settings:
    return Settings()


def missing_required_settings(settings: Settings | None = None) -> list[str]:
    """Return deployment-critical settings that are blank, without values."""
    settings = settings or get_settings()
    required = {
        "SUPABASE_URL": settings.supabase_url,
        "SUPABASE_SERVICE_ROLE_KEY": settings.supabase_service_role_key,
        "QDRANT_URL": settings.qdrant_url,
        "COHERE_API_KEY": settings.cohere_api_key,
        "LLM_API_KEY": settings.llm_api_key,
    }
    return [name for name, value in required.items() if not str(value).strip()]


def invalid_security_settings(settings: Settings | None = None) -> list[str]:
    """Return unsafe deployment configuration names without secret values."""
    settings = settings or get_settings()
    invalid: list[str] = []
    if not settings.cors_origins:
        invalid.append("CORS_ORIGINS")
    elif "*" in settings.cors_origins:
        invalid.append("CORS_ORIGINS (wildcard is incompatible with credentials)")
    if settings.environment == "production" and any(
        origin.startswith("http://") and "localhost" not in origin
        for origin in settings.cors_origins
    ):
        invalid.append("CORS_ORIGINS (production origins must use HTTPS)")
    if settings.rate_limit_backend not in ("supabase", "memory"):
        invalid.append("RATE_LIMIT_BACKEND")
    return invalid


def invalid_feature_settings(settings: Settings | None = None) -> list[str]:
    """Return architecture switches with unsupported values."""
    settings = settings or get_settings()
    invalid: list[str] = []
    if settings.retrieval_mode not in ("legacy", "qdrant_hybrid"):
        invalid.append("RETRIEVAL_MODE (use legacy or qdrant_hybrid)")
    if settings.relevance_grader not in ("llm", "rerank", "hybrid"):
        invalid.append("RELEVANCE_GRADER (use llm, rerank, or hybrid)")
    if not (
        settings.rerank_floor_score
        <= settings.rerank_threshold
        <= settings.rerank_confident_score
    ):
        invalid.append(
            "RERANK_* (need RERANK_FLOOR_SCORE <= RERANK_THRESHOLD <= RERANK_CONFIDENT_SCORE)"
        )
    return invalid
