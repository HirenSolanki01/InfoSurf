# InfoSurf Architecture & Design Decisions

## System Overview

InfoSurf separates web presentation (`frontend/`, React 19 + Vite) from stateful RAG orchestration (`backend/`, FastAPI), relational metadata (`SQLAlchemy` + `Alembic`), and vector similarity storage (`Qdrant Cloud`).

```mermaid
flowchart TB
    Browser["React SPA (In-Memory JWT + HttpOnly Refresh Cookie)"]
    API["FastAPI Backend (CORS, TrustedHost, Rate Limit, Request-ID)"]
    DB[("SQL DB (SQLite Dev / PostgreSQL Prod via Alembic)")]
    Qdrant[("Qdrant Cloud (384-dim Cosine + Tenant Indexes)")]
    Ext["External Content (Safe HTTP / GitHub ZIP / YouTube) & LLMs"]

    Browser -->|HTTPS / SSE| API
    API --> DB
    API -->|Filtered Tenant Queries| Qdrant
    API -->|SSRF-Guarded / Server Keys| Ext
```

---

## Key Design Decisions & Trade-Offs

### 1. Multi-Tenancy via Single Qdrant Collection + Mandatory Payload Filters
- **Decision:** Store all chunks in one Qdrant collection (`QDRANT_COLLECTION`) with indexed `user_id` (`INTEGER`), `workspace_id` (`INTEGER`), `doc_id` (`INTEGER`), and `content_hash` (`KEYWORD`) payload fields, enforced centrally inside `rag_service.py`.
- **Trade-Off:** Creating separate collections per user/workspace hits Qdrant Cloud collection-count limits quickly and increases RAM overhead. Filtering a shared collection with payload indexes scales cleanly across thousands of workspaces, provided every search/delete API constructs the tenant `Filter` centrally (verified by unit and IDOR tests).

### 2. Memory-Only Access Token + Rotating HttpOnly Refresh Cookie
- **Decision:** Access tokens (15-minute TTL) exist strictly in JavaScript module memory (`frontend/src/services/api.js`), while 7-day refresh tokens live in `HttpOnly`, `SameSite=Strict`, `Path=/api/auth` cookies backed by hashed `refresh_tokens` DB records.
- **Trade-Off:** Storing JWTs in `localStorage` survives tabs silently without cookies but exposes tokens to any XSS payload. In-memory storage requires one `/api/auth/refresh` round-trip on page reload (and custom header + `Origin` CSRF validation), in exchange for isolating long-lived credentials from JS and enabling immediate server-side revocation + reuse detection.

### 3. Asynchronous Document Ingestion with Status Polling & Retry
- **Decision:** PDF uploads (`POST /upload`), link imports (`POST /add-link`), and retries (`POST /documents/{id}/retry`) return `202 Accepted` immediately with `status="processing"`, executing chunking and Qdrant upserts in `BackgroundTasks`. Stuck `processing` rows older than `PROCESSING_TIMEOUT_MINUTES` are swept on startup.
- **Trade-Off:** Avoids holding HTTP connections open and hitting proxy timeouts during large PDF/repo ingestion; requires the frontend to poll `GET /documents` while items are `processing` and expose an explicit `Retry` button on `failed` items. For multi-worker scale-out, `BackgroundTasks` can be swapped for a dedicated Redis task queue without changing the API contract.

### 4. Server-Side LLM Credentials, Encrypted BYOK Vault & Strict Allowlists
- **Decision:** Remove user-supplied `apiKey` / `ollamaUrl` from `ChatQuery` and browser `localStorage`. `SettingsModal` queries `GET /api/settings/providers`, uses a custom dark accessible listbox dropdown matching InfoSurf's UI, and lets authenticated users optionally store personal Gemini/OpenAI API keys via `PUT /api/settings/api-keys` (encrypted at rest per user in `user_llm_keys` with only masked `••••` hints returned to the browser). Chat requests only pass `provider` + allowlisted `model`.
- **Trade-Off:** Eliminates SSRF via client-supplied `ollamaUrl` and prevents secret leakage via `localStorage`, URLs, or logs while still giving users self-service encrypted BYOK support alongside server-managed fallback keys.

### 5. Deterministic UUIDv5 Point IDs + Content Deduplication
- **Decision:** Vector point IDs are deterministic `uuid5(NAMESPACE_DNS, f"{user_id}:{workspace_id}:{doc_id}:{chunk_index}")`, and `content_hash` (`SHA-256`) avoids re-embedding identical content within a workspace.
- **Trade-Off:** Slightly more upfront bookkeeping on ingestion, in exchange for idempotent retries and zero duplicate vectors during partial failures or re-indexing via `backend/scripts/reindex_to_qdrant_cloud.py`.

