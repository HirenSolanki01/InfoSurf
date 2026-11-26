# InfoSurf

InfoSurf is a security-hardened, multi-tenant Retrieval-Augmented Generation (RAG) knowledge hub built with **FastAPI**, **SQLAlchemy + Alembic**, **Qdrant Cloud**, and **React 19 + Vite**. Users organize PDFs, web pages, YouTube transcripts, and public GitHub repositories into isolated workspaces and query them with cited answers across local extractive search or server-configured LLMs (Ollama, Google Gemini, OpenAI).

---

## Features

- **Multi-Source Ingestion:** Upload PDFs (`pypdf` + magic-byte validation), scrape documentation pages, extract YouTube video metadata/transcripts, and index public GitHub repositories via ZIP archives with zip-bomb, path-traversal, and secret-redaction guards.
- **Multi-Tenant Qdrant Cloud RAG:** Chunked embeddings (`all-MiniLM-L6-v2`, 384-dim) stored in **Qdrant Cloud** with payload indexes on `user_id`, `workspace_id`, `doc_id`, and `content_hash`, strictly filtered by authenticated owner and workspace on every search and deletion.
- **Pluggable Server-Side LLMs & SSE Streaming:** Supports zero-dependency `local` extractive synthesis, `ollama`, `gemini`, and `openai` via server-side allowlists and Server-Sent Events (`/query/stream`) with prompt-injection delimiter escaping and citation post-validation.
- **Hardened Authentication & Browser Security:** Argon2id password hashing (transparent upgrade from legacy PBKDF2), account lockout, 15-minute JWTs (`iss`/`aud`/`jti` verified) stored only in memory on the client, rotating HttpOnly refresh cookies with CSRF checks, rate limiting (`slowapi`), strict CORS/TrustedHost/CSP headers, and sanitized Markdown rendering (`react-markdown` + `rehype-sanitize`).

---

## Architecture

```mermaid
flowchart LR
    A["Sources<br/>(PDF, Web, YouTube, GitHub)"] --> B["Ingestion & Validation<br/>(SSRF Guard, Zip Limits, Secret Redaction)"]
    B --> C["Chunking<br/>(Recursive Splitter + Page Metadata)"]
    C --> D["Embeddings<br/>(all-MiniLM-L6-v2, 384-dim)"]
    D --> E[("Qdrant Cloud<br/>user_id + workspace_id indexed")]
    Q["User Query + History"] --> R["Multi-Tenant Retrieval<br/>(Filtered Vector Search + Threshold / Rerank)"]
    E --> R
    R --> L["LLM Synthesis / Local Extractive<br/>(Server-Side Keys + Prompt Hardening)"]
    L --> O["Cited Answer<br/>(Validated [n] Citations + SSE Stream)"]
```

For design decisions and trade-offs, see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). For threat modeling and vulnerability remediation details, see [docs/SECURITY.md](docs/SECURITY.md) and [docs/HARDENING_REPORT.md](docs/HARDENING_REPORT.md).

---

## Tech Stack

| Layer | Technology |
| --- | --- |
| **Backend API** | FastAPI, Uvicorn, Pydantic Settings (`pydantic-settings`), `slowapi` |
| **Database & Migrations** | SQLAlchemy 2.0, Alembic (SQLite in dev, PostgreSQL via `psycopg` in prod) |
| **Vector Store & Embeddings** | Qdrant Cloud (`qdrant-client`, `tenacity` retries), `sentence-transformers` |
| **Parsing & Ingestion** | `pypdf`, `beautifulsoup4`, `youtube-transcript-api`, `langchain-text-splitters`, `safe_http` SSRF client |
| **Auth & Crypto** | `argon2-cffi` (Argon2id), `PyJWT` (HS256) |
| **Frontend** | React 19, Vite, `lucide-react`, `react-markdown`, `rehype-sanitize` |
| **Quality & Security Tooling** | `pytest`, `pytest-cov`, `ruff`, `mypy`, `pip-audit`, `oxlint`, `prettier`, Vitest + RTL, `npm audit`, Gitleaks, CodeQL |

---

## Quick Start

### Option 1: Docker Compose (Recommended)

1. **Copy the root environment template and fill required secrets:**
   ```bash
   cp .env.example .env
   ```
   Generate a strong `SECRET_KEY`:
   ```bash
   python -c "import secrets; print(secrets.token_urlsafe(64))"
   ```
   Set `POSTGRES_PASSWORD`, `DATABASE_URL`, `QDRANT_URL`, and `QDRANT_API_KEY` in `.env`.

2. **Start in production-like mode** (using Qdrant Cloud, ignoring `docker-compose.override.yml`):
   ```bash
   docker compose -f docker-compose.yml up --build -d
   ```
   Or start in **development hot-reload mode** (automatically applies `docker-compose.override.yml`):
   ```bash
   docker compose up --build
   ```
   For offline development without Qdrant Cloud, enable the optional local Qdrant profile:
   ```bash
   docker compose --profile local-qdrant up --build
   ```
   > PostgreSQL and optional local Qdrant ports are bound strictly to the internal Docker network (`postgres` is never published on host ports).

3. **Verify health:**
   - Liveness: `http://localhost:8000/health`
   - Readiness (SQL + Qdrant): `http://localhost:8000/ready`
   - Frontend: `http://localhost:8080` (production Nginx) or `http://localhost:5173` (dev override)

### Option 2: Local Development (Without Docker)

#### Backend
```bash
cd backend
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS / Linux:      source .venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
cp .env.example .env
# Edit backend/.env and set a >=32-char SECRET_KEY
alembic upgrade head
python run.py
```

#### Frontend
```bash
cd frontend
cp .env.example .env
npm ci
npm run dev
```

---

## Environment Variables

| Variable | Default / Example | Required | Description |
| --- | --- | --- | --- |
| `ENVIRONMENT` | `development` (`development \| production`) | Yes | Controls strict production checks, HTTPS cookies, HSTS, and OpenAPI `/docs` visibility. |
| `SECRET_KEY` | — | **Yes** | JWT signing key (minimum 32 chars; no weak/placeholder strings allowed). App refuses to start if invalid. |
| `DATABASE_URL` | `sqlite:///./database.db` | Yes | SQLAlchemy DSN. Production should use `postgresql+psycopg://...`. |
| `FRONTEND_ORIGINS` | `http://localhost:5173` | Yes | Comma-separated explicit CORS origins (wildcards forbidden in production). |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,testserver` | Yes | Comma-separated hosts enforced by `TrustedHostMiddleware`. |
| `QDRANT_URL` | `https://<cluster>.cloud.qdrant.io:6333` | **Prod** | Qdrant Cloud REST/HTTPS URL. Must be HTTPS in production; unset only allowed in `development` local mode. |
| `QDRANT_API_KEY` | — | **Prod** | Qdrant Cloud API key (`SecretStr`). |
| `QDRANT_COLLECTION` | `infosurf_chunks` | No | Target Qdrant collection name. |
| `EMBEDDING_MODEL` | `all-MiniLM-L6-v2` | No | SentenceTransformer embedding model (384-dim for default). |
| `QDRANT_SCORE_THRESHOLD` | `0.30` | No | Minimum cosine similarity score (`0.0`–`1.0`) for retrieved chunks. |
| `LLM_PROVIDER` | `local` | No | Default provider: `local`, `ollama`, `gemini`, or `openai`. |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | No | Server-configured Ollama base URL (host checked against `ALLOWED_OLLAMA_HOSTS`). |
| `OLLAMA_MODEL` | `llama3.1` | No | Default Ollama model from server allowlist. |
| `GEMINI_API_KEY` | — | No | Server-side Google Gemini API key (sent via `x-goog-api-key` header). |
| `GEMINI_MODEL` | `gemini-2.0-flash` | No | Default Gemini model from server allowlist. |
| `OPENAI_API_KEY` | — | No | Server-side OpenAI API key. |
| `OPENAI_MODEL` | `gpt-4o-mini` | No | Default OpenAI model from server allowlist. |
| `GROQ_API_KEY` | — | No | Server-side Groq API key for high-speed LPU inference. |
| `GROQ_MODEL` | `llama-3.3-70b-versatile` | No | Default Groq model from server allowlist. |
| `GITHUB_TOKEN` | — | No | Optional server-side GitHub token for higher repo download limits. |
| `RAG_TOP_K` | `5` | No | Maximum vector chunks retrieved per query. |
| `MAX_CONTEXT_CHARS` | `12000` | No | Hard character cap on retrieved context injected into LLM prompts. |
| `CHAT_HISTORY_TURNS` | `6` | No | Prior conversation turns included for query rewriting & context. |
| `ENABLE_RERANKER` | `false` | No | Enables optional CrossEncoder reranking on retrieved chunks. |
| `MAX_UPLOAD_MB` | `15` | No | Maximum PDF upload size and request body limit. |
| `VITE_API_URL` | `http://localhost:8000` | Frontend | Backend API base URL compiled into the Vite bundle and `<meta>` CSP `connect-src`. |

---

## Qdrant Cloud Setup & Re-Indexing

1. Create a cluster in [Qdrant Cloud](https://cloud.qdrant.io/) and copy the cluster HTTPS URL (`:6333`) and scoped API key.
2. Set `QDRANT_URL` and `QDRANT_API_KEY` in `.env`.
3. On startup or first vector operation, InfoSurf verifies the collection exists with matching vector dimensionality and creates keyword payload indexes (`user_id`, `workspace_id`, `doc_id`, `content_hash`).
4. **Migrating existing documents from local storage (`backend/vector_store/`) to Qdrant Cloud:**
   Local Qdrant SQLite files are **not** copied. Rebuild your Qdrant Cloud vectors cleanly from the SQL `documents` table:
   ```bash
   cd backend
   # Preview document & chunk counts without writing
   python scripts/reindex_to_qdrant_cloud.py --dry-run

   # Resumable idempotent upsert to Qdrant Cloud
   python scripts/reindex_to_qdrant_cloud.py --checkpoint-file .reindex.ckpt
   ```

---

## Database Migrations (Alembic)

InfoSurf does not call `Base.metadata.create_all()` at runtime. Apply schema migrations explicitly before running the server:

```bash
cd backend
alembic upgrade head
```

For production PostgreSQL deployments, set `DATABASE_URL=postgresql+psycopg://...` and run `alembic upgrade head` during deployment prior to starting `uvicorn`.

---

## API Overview

| Group | Endpoints | Notes |
| --- | --- | --- |
| **Health** | `GET /health`, `GET /ready` | Liveness and SQL + Qdrant Cloud connectivity checks. |
| **Auth** | `POST /api/auth/signup`, `POST /api/auth/login`, `POST /api/auth/refresh`, `POST /api/auth/logout`, `POST /api/auth/change-password`, `GET /api/auth/me`, `DELETE /api/auth/me` | Rotating HttpOnly refresh cookie + 15-min Bearer access token; `DELETE /api/auth/me` purges SQL + Qdrant vectors. |
| **Workspaces** | `GET /api/workspaces`, `POST /api/workspaces`, `DELETE /api/workspaces/{id}` | Strictly owner-scoped; workspace deletion deletes all associated vectors. |
| **Ingestion & Docs** | `GET /api/chat/{ws}/documents`, `GET /api/chat/{ws}/documents/{doc}/content`, `POST /api/chat/{ws}/upload`, `POST /api/chat/{ws}/add-link`, `POST /api/chat/{ws}/documents/{doc}/retry`, `DELETE /api/chat/{ws}/documents/{doc}` | Async background indexing with status polling, retry on failure, and paginated content preview. |
| **RAG & Settings** | `POST /api/chat/{ws}/query`, `POST /api/chat/{ws}/query/stream`, `GET /api/chat/{ws}/history`, `GET /api/settings/providers`, `PUT /api/settings/api-keys`, `DELETE /api/settings/api-keys/{provider}` | Non-streaming JSON or SSE streaming with `[n]` citation validation, custom model support, and encrypted per-user BYOK API key storage (Gemini, OpenAI, Groq). |

---

## Testing & Verification

```bash
# Backend lint, typecheck, coverage (>=80%), and vulnerability audit
cd backend
ruff check .
mypy app
pytest --cov=app --cov-fail-under=80 --cov-report=term-missing
pip-audit -r requirements.txt

# Frontend lint, unit/security tests, production build, and audit
cd frontend
npm run lint
npm test
npm run build
npm audit --audit-level=high
```

---

## Security Model

InfoSurf follows defense-in-depth across identity, ingestion, vector storage, LLM orchestration, and the browser client. See [docs/SECURITY.md](docs/SECURITY.md) for the threat model and disclosure process, and [docs/HARDENING_REPORT.md](docs/HARDENING_REPORT.md) for the full audit checklist and deployment steps.

## Known Limitations & Roadmap

- **Rate limiting backend:** `slowapi` uses in-memory storage by default; multi-replica production deployments should configure Redis storage (`STORAGE_URI`) or an API gateway rate limiter.
- **Background jobs:** Document ingestion currently runs in FastAPI `BackgroundTasks`; high-volume deployments should move workers to Celery/ARQ/Dramatiq backed by Redis.
- **OCR / Non-text PDFs:** Scanned image-only PDFs without embedded text layers are rejected (`no extractable text`) until optional OCR support is added.
- **Planned:** OIDC/SSO enterprise login, shared team workspaces with RBAC, and Redis-backed rate limiting & background worker queues.
