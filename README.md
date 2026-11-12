# InfoSurf

AI-powered multi-tenant RAG knowledge hub built with FastAPI, SQLAlchemy, Qdrant, and React.

## Vector Store Migration (Qdrant Cloud)

InfoSurf uses **Qdrant Cloud** via `QDRANT_URL` and `QDRANT_API_KEY` (falling back to local development storage only when `ENVIRONMENT=development` and `QDRANT_URL` is unset).

> **Important:** Old local vector directories (`backend/vector_store/`, `vector_store/`) are **not** copied when migrating to Qdrant Cloud. Instead, rebuild the Qdrant Cloud collection directly from your SQL `documents` table using `backend/scripts/reindex_to_qdrant_cloud.py`:

```bash
cd backend
# Preview documents and chunk counts without writing to Qdrant
python scripts/reindex_to_qdrant_cloud.py --dry-run

# Re-chunk, re-embed, and idempotently upsert all documents into Qdrant Cloud
python scripts/reindex_to_qdrant_cloud.py --checkpoint-file .reindex.ckpt
```

## Database Migrations (Alembic)

InfoSurf no longer auto-creates tables on application startup. Apply database schema migrations with Alembic before starting the backend (supports SQLite for local development and PostgreSQL via `DATABASE_URL`):

```bash
cd backend
alembic upgrade head
```

For PostgreSQL in production, set `DATABASE_URL` (e.g., `postgresql+psycopg://user:password@host:5432/infosurf`) and run `alembic upgrade head` before booting `uvicorn`.
