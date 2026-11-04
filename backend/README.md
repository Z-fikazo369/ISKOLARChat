# ISKOLARChat RAG Backend

FastAPI service implementing the agentic RAG architecture:

| Diagram component | Code |
|---|---|
| Document upload + processing queue (Phase 1) | `app/workers/document_ingestion.py` (durable Supabase queue) |
| PDF text extraction — PyMuPDF (Phase 2.1) | `app/pipeline/extract.py` |
| Multimodal captioning — Moondream (Phase 2.2) | `app/pipeline/caption.py` (tables → markdown in `extract.py`) |
| Semantic chunking with overlap (Phase 2.3) | `app/pipeline/chunk.py` |
| Cohere Embed v3 (Phase 2.4) | `app/services/embeddings.py` |
| Qdrant Cloud indexing (Phase 2.5) | `app/services/vectorstore.py` |
| Hybrid retrieval: semantic + BM25 (Phase 3.1) | `app/services/retrieval.py`, `app/services/bm25.py` |
| Reciprocal Rank Fusion (Phase 3.2) | `_rrf_merge` in `app/services/retrieval.py` |
| LangGraph agent: decompose → grade G(ci) → route (Phase 4) | `app/agent/graph.py` |
| Grounded generation (Gemini, provider-configurable) | `generate` node in `app/agent/graph.py` |
| Shared semantic answer cache + admin maintenance | `app/services/semantic_cache.py`, `app/routers/cache_admin.py` |
| HITL escalation + dashboard | `escalate` node → `chat_requests` table → AdminDashboard |
| Knowledge loop (auto-ingest verified answers) | `app/routers/hitl.py` → `ingest_hitl_answer` |
| RAGAS metrics | `eval/ragas_eval.py` |

## Setup

```powershell
cd backend
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
# Create .env manually, then add the required keys listed below.
```

Required accounts/keys:
1. **Supabase** — project URL + `service_role` key (Settings → API). Run
   every file in `supabase/` in numeric order in the SQL Editor first.
2. **Qdrant Cloud** — free cluster at cloud.qdrant.io.
3. **Cohere** — trial key at dashboard.cohere.com.
4. **LLM provider** — an OpenRouter API key. `LLM_MODEL` is used for chat,
   relevance grading, and image questions unless the optional
   `LLM_FAST_MODEL` (classify/rewrite) or `LLM_GRADER_MODEL` is set; there is
   no per-request model selector.
5. **Moondream** (optional) — image captioning; skipped if key is empty.

## Run

```powershell
uvicorn app.main:app --reload --port 8000
```

Frontend expects the API at `http://localhost:8000` (override with
`VITE_API_URL` in `.env.local`).

To use MiniMax through OpenRouter, configure `backend/.env` as follows:

```env
LLM_BASE_URL=https://openrouter.ai/api/v1
LLM_API_KEY=your_new_openrouter_api_key
LLM_MODEL=minimax/minimax-m3.1-flash
```

The `:free` variant of this model was retired by OpenRouter (Oct 2026); the
paid model requires OpenRouter credits. Model availability, pricing, and
request limits are controlled by OpenRouter and the upstream provider, so
check OpenRouter's current model catalog before relying on any model ID.
Prompts and retrieved document context are sent to OpenRouter and its upstream
provider. Do not put the API key in frontend environment variables or commit it.

Old `LLM_FLASH_MODEL`, `LLM_PRO_MODEL`, `GRADER_MODEL`, and `VISION_MODEL`
entries are ignored and can be removed.

Free-tier models are often briefly overloaded. A busy model (HTTP 5xx) is
retried once after 2 seconds; if it is still busy, or its quota is spent
(HTTP 429), the models in `LLM_FALLBACK_MODELS` (comma-separated, same
provider) are tried in order, e.g.
`LLM_FALLBACK_MODELS=gemini-2.5-flash,gemini-2.5-flash-lite`.

If OpenRouter returns HTTP 429, check its free-model limits and availability.
The backend does not retry automatically because quota retry delays may be
long. HTTP 403 can indicate a disabled key, spend limit, or blocked access;
check the OpenRouter key and account settings.

### Semantic answer cache

- The shared semantic cache reuses high-confidence answers across backend
  instances and invalidates generated answers when the knowledge base or
  answer prompt changes. Admin-verified answers remain cached until the
  answered request is deleted or re-resolved. Semantic matches are checked
  only on the first message of a conversation or for standalone questions in
  a conversation; contextual follow-ups bypass the cache to avoid ignoring
  prior context.
- Repeated exact query embeddings are reused in-process, and cache metric
  writes run in the background so metrics do not delay chat responses.
- Exact cached questions are checked directly in Qdrant before calling the
  embedding provider, reducing lookup latency for repeated identical questions.
- Admin-verified answers are added to the shared cache after ingestion and
  take precedence over generated answers. Unrelated knowledge-base updates
  preserve these entries; deleting the answered request removes its cache
  entry, and re-resolving it replaces the cached answer.
- Apply `supabase/0018_shared_semantic_cache_locks.sql` to enable cross-instance
  coordination when identical uncached questions arrive simultaneously.
  Without this migration, normal answer caching still works, but separate
  backend instances may process the same cache miss at the same time.
- When a matching question is already being answered, other requests wait for
  the shared result instead of issuing a duplicate LLM pipeline.
- Logs distinguish cache hits (`agent_stream_cached`) from history-based skips
  (`semantic_cache_skipped`) and include cache lookup timing.
- Cache maintenance endpoints remain available to authorized admins.
- The legacy FAQ table from `supabase/0017_chat_faqs.sql` is unused and left
  untouched.
- Apply `supabase/0016_semantic_cache_maintenance.sql` only if using the
  backend cache metrics endpoints. Cache-hit counts indicate when the agent
  pipeline was skipped; they are not an exact count of Gemini tokens saved.

## Sign-up and usage limits

Students and visitors can sign up with any Google account or email (migration
`supabase/0019_open_signup_any_email.sql` removed the `.edu`-only rule); no
approval is needed. One person may create several accounts, so usage is bounded
per account instead (admins are exempt from the daily caps):

```env
CHAT_LIMIT_PER_MINUTE=15
CHAT_LIMIT_PER_DAY=50        # questions per account per 24 h (0 = no daily cap)
FILE_LIMIT_PER_MINUTE=6
FILE_LIMIT_PER_DAY=10        # questions about attached files
ESCALATE_LIMIT_PER_DAY=10    # "Forward to admin" requests
```

## Architecture v2 switches

Latency/scalability features (local JWT auth, fast LLM lane, Qdrant native
hybrid search, reranker grading) are opt-in `.env` switches that default to
the original behavior. See [docs/ARCHITECTURE_V2.md](../docs/ARCHITECTURE_V2.md)
for every switch, the recommended rollout order, and rollback procedures.

## Endpoints

- `POST /api/chat` — student question → agentic RAG answer or HITL escalation
- `POST /api/chat/stream` — same, streamed as Server-Sent Events
- `POST /api/chat/file` — question about an attached PDF/DOCX/TXT/image (never ingested)
- `POST /api/chat/escalate` — student forwards a partial answer to the admins
- `GET|DELETE /api/admin/cache` — semantic cache metrics / clear generated entries (admin)
- `POST /api/hitl/{id}/reject`, `DELETE /api/hitl/{id}`, `DELETE /api/hitl/pending` — HITL queue management (admin)
- `POST /api/documents/{id}/ingest` — queue an uploaded PDF for ingestion (admin)
- `DELETE /api/documents/{id}` — remove file + vectors + DB row (admin)
- `POST /api/hitl/{id}/resolve` — answer an escalated query and re-ingest it (admin)
- `POST /api/admin-applications/{id}/review` — atomic approval/rejection (superadmin)
- `GET /api/health` — liveness (the process is running)
- `GET /api/health/ready` — readiness (configuration, dependencies, and worker)

`POST /api/compare` is disabled by default. A controlled deployment must set
`COMPARE_ENDPOINT_ENABLED=true`; enabled calls still require authentication.

Protected endpoints take the Supabase session JWT as
`Authorization: Bearer <token>`; the React helper `src/lib/api.js` adds it
automatically. Liveness/readiness remain unauthenticated for deployment probes.

## Evaluation (RAGAS)

```powershell
pip install ragas datasets pandas
# create eval/testset.csv with columns: question,ground_truth
python eval/ragas_eval.py <student_jwt>
```
