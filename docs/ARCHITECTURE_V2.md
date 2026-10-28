# ISKOLARChat Backend — Architecture v2

Goal: keep the full agentic RAG pipeline at **5–10 s** (time to a complete
answer) as users and the knowledge base grow, and answer repeated topics from
the shared cache in well under a second.

Every change is behind an `.env` switch. **With no new `.env` values the
backend behaves exactly like before** (aside from the bug fixes below), so each
part can be turned on, measured, and turned back off independently.

## What changed

| Stage | Before | v2 | Switch (default = old behavior) |
|---|---|---|---|
| Auth | Supabase Auth call + `profiles` read on every request | JWT verified in-process (project JWKS, ES256), role cached briefly | `AUTH_LOCAL_JWT=false`, `AUTH_PROFILE_CACHE_SECONDS=0` |
| Concurrency | ~40 worker threads; 1 shared 6-slot LLM queue | 100 threads; separate **fast lane** for classify/grade so they never wait behind streaming answers | `THREADPOOL_MAX_WORKERS=100`, `LLM_FAST_MAX_CONCURRENT_REQUESTS=6` |
| Classify / rewrite / decompose | Main model, `effort=low` | Optional dedicated fast model and effort | `LLM_FAST_MODEL=` (empty = `LLM_MODEL`), `LLM_FAST_EFFORT=low` |
| Reasoning ("thinking") per stage | Fixed: classify `low`, grade `medium`, answer provider default | Per-stage, and `none` disables thinking | `LLM_FAST_EFFORT=low`, `LLM_GRADER_EFFORT=medium`, `LLM_ANSWER_EFFORT=` |
| Cache single-flight | Waited up to **600 s** polling every 1 s | Waits ≤ 8 s (0.5 s polls), then computes itself; lease 120 s | `SEMANTIC_CACHE_LOCK_WAIT_SECONDS=8` |
| Cache lookup | KB version read from Supabase per lookup; 2 sequential vector queries | KB version cached 5 s; both vector queries in one request | always on |
| Embeddings | 1 Cohere call per sub-query | 1 call for all sub-queries + in-process cache | always on |
| Hybrid retrieval | Qdrant dense + **in-memory** BM25 (full rebuild on every KB change, per instance) | Dense + sparse BM25 **inside Qdrant**, one batch request; no RAM index | `RETRIEVAL_MODE=legacy` |
| Relevance grading G(ci) | LLM grader | `rerank` (Cohere Rerank) or `hybrid` (rerank; LLM only for borderline cases) | `RELEVANCE_GRADER=llm` |

RRF fusion (k = 60), the routing rule, HITL escalation, and the answer prompt
are unchanged in every mode.

## Recovery and rollback

The system can be recovered at four levels, from the lightest to the heaviest.

### 1. Automatic, at runtime (no action needed)

| If this fails | The backend automatically |
|---|---|
| Qdrant hybrid query | uses legacy retrieval for that request |
| Hybrid collection missing / fewer chunks than legacy at startup | starts in legacy mode (logged; visible in `/api/health/ready`) |
| Cohere Rerank | grades with the LLM grader |
| Local JWT verification has no key (JWKS unreachable, unknown key) | verifies with Supabase Auth (never accepts an unverified token) |
| Startup warm-up (Supabase/Qdrant briefly down) | retries in the background until ready |
| Vision model call for an attached image | falls back to Moondream (if `MOONDREAM_API_KEY` is set) |
| Waiting for an identical in-flight question | computes the answer itself after 8 s |

### 2. Per feature, via `.env` (restart required)

Set the switch back to its default value from the table above and restart the
backend. `GET /api/health/ready` shows the active `retrieval_mode` and
`relevance_grader`, so you can confirm the rollback took effect.

### 3. Data

- **No Supabase migration was added.** The database schema is unchanged.
- The legacy Qdrant collection is never modified by the hybrid build script and
  keeps receiving every ingest/delete, so `RETRIEVAL_MODE=legacy` is always
  current. The hybrid collection is a separate copy that can be deleted and
  rebuilt at any time (`--recreate`) without embedding costs.
- Cost: while both collections exist, chunk storage in Qdrant is doubled.

### 4. Code

- `backup/pre-architecture-v2`: exact system state before v2 (all
  previously uncommitted work included).
- `feat/architecture-v2`: this work.
- `main`: untouched.

```powershell
git checkout backup/pre-architecture-v2   # run the pre-v2 system
git checkout feat/architecture-v2         # back to v2
```

## Rollout order

Measure between steps (per-stage timings are logged as
`agent_stage_completed trace_id=… stage=… duration_ms=…`).

**Step 1: no re-index, low risk**

```env
AUTH_LOCAL_JWT=true
AUTH_PROFILE_CACHE_SECONDS=60
THREADPOOL_MAX_WORKERS=100
LLM_FAST_MAX_CONCURRENT_REQUESTS=12
LLM_MAX_CONCURRENT_REQUESTS=12        # match your provider's paid-tier limits
# A fast model from the same provider as LLM_MODEL. Check the provider's
# current catalog; e.g. a "flash-lite" class model.
LLM_FAST_MODEL=
# Provider-specific. Some models accept "none" to disable thinking; leave
# "low" if unsure, and confirm with the provider's documentation.
LLM_FAST_EFFORT=low
```

Notes:
- The Supabase project publishes an **ES256** key, so `AUTH_LOCAL_JWT` works
  without `SUPABASE_JWT_SECRET`, provided access tokens are signed with that key.
  If they are still signed with the legacy HS256 secret, requests fall back to
  the remote check (safe, no speed-up) until `SUPABASE_JWT_SECRET` is set or
  the project rotates to the asymmetric key.
- With local JWT, a logged-out session stays valid until its token expires
  (Supabase default: 1 hour). With the profile cache, a role change takes up to
  `AUTH_PROFILE_CACHE_SECONDS` to apply.
- Concurrency limits do not raise the provider's own rate limits. Free-tier
  models will return HTTP 429 under concurrent load regardless of these values.

**Step 2: Qdrant native hybrid retrieval**

```powershell
cd backend
python -m scripts.build_hybrid_index   # copies existing vectors; no Cohere cost
```

Then set `RETRIEVAL_MODE=qdrant_hybrid` and restart. Keyword scoring changes
slightly (Qdrant's IDF formula, BM25 k1=1.2 vs. 1.5 before); the tokenizer is
the same, so Filipino/Taglish terms match as before.

**Step 3: reranker (only after calibration on the eval set)**

```env
RELEVANCE_GRADER=hybrid
RERANK_MODEL=rerank-v3.5
RERANK_CANDIDATES=20
RERANK_THRESHOLD=0.3          # placeholders: calibrate before use
RERANK_CONFIDENT_SCORE=0.7
RERANK_FLOOR_SCORE=0.05
```

Rerank scores are not on the LLM rubric's scale. Run the eval set (including
questions that are **not** in the knowledge base and should escalate) with
`llm`, `rerank`, and `hybrid`, and compare answer quality, escalation accuracy,
and latency before switching. The `/compare` view's grade labels still follow
the LLM rubric; read rerank scores there as relative, not by those labels.

## Measured: reasoning is the dominant cost (Oct 28, 2026)

One fresh question and one Taglish follow-up, cache off, OpenRouter free tier
(`nemotron-3.5-lightning:free` for classify, `nemotron-3.5-super-vl:free`
for grade/answer):

| Stage | Thinking on (old defaults) | `LLM_FAST_EFFORT=none`, `LLM_GRADER_EFFORT=none`, `LLM_ANSWER_EFFORT=none` |
|---|---|---|
| classify | 23.4 s / 63.3 s | 2.7 s / 1.3 s |
| retrieve | 3.4 s / 1.9 s | 3.0 s / 0.8 s |
| grade | 23.9 s / 41.7 s | 1.0 s / 0.8 s |
| generate | 45.5 s / 9.8 s | 1.1 s / 5.0 s |
| **total** | **97 s / 117 s** | **8.8 s / 8.2 s** |

Escalation check (3 questions that are not in the knowledge base):
- grader `none`: 2 of 3 escalated; the third was answered with an honest
  "couldn't find" but no HITL ticket (~2–9 s each).
- grader provider default (`LLM_GRADER_EFFORT=` empty): 3 of 3 escalated, but
  ~6–19 s per question.
- grader `low`: not measured (free-tier daily limit reached).

Free tier limit: 50 requests/day (1,000/day after adding 10 credits). One
uncached question costs ~3 requests.

## Bug fixes included (always on)

- `/api/chat` always returned `partial=false`: `partial`/`graded_candidates`
  were missing from `AgentState`, so LangGraph dropped them.
- `CHUNK_OVERLAP_WORDS=0` made chunks grow without bound.
- A document was marked `failed` when only the post-ingest notification failed,
  although its chunks were already searchable.
- Deleting an answered HITL request could orphan its knowledge chunk when
  cleanup failed; it now returns 503 so the admin can retry.
- Startup warm-up never retried; readiness stayed 503 until a restart.
- `<think>` tags split across stream chunks leaked reasoning into answers.
- RRF reported BM25 scores as `semantic_score` for keyword-only chunks.
- KB-version race between instances (version is now bumped before rebuilding).
- `lookup_exact` made one Supabase call per cached point.
- `scripts/cleanup_hitl.py` never notified running instances.
- Moondream image fallback was unreachable; Moondream captions always sent
  `image/jpeg` regardless of format.

## Not done yet

- Category (metadata) filtering: needs a `documents.category` column, an
  admin UI field, and categorized existing documents.
- Async conversion (AsyncOpenAI/AsyncQdrant) and Redis: deferred until load
  tests show the thread-pool approach is insufficient.
- Load testing (Locust) and eval-set calibration of the reranker.
