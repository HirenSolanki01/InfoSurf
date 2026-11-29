"""Qdrant Cloud and local-dev vector store service for multi-tenant RAG."""

from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import uuid
import warnings
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from langchain_text_splitters import RecursiveCharacterTextSplitter
from qdrant_client import QdrantClient
from qdrant_client.http import exceptions as qdrant_exceptions
from qdrant_client.http import models as qmodels
from sqlalchemy.orm import Session
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from app.config import settings

if TYPE_CHECKING:
    from sentence_transformers import SentenceTransformer

logger = logging.getLogger(__name__)

_CHUNK_ID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_DNS, "infosurf.qdrant.chunk")
_PAGE_MARKER_RE = re.compile(r"---\s*Page\s+(\d+)\s*---")
_UPSERT_BATCH_SIZE = 64
_EMBED_BATCH_SIZE = 32

_qdrant_lock = threading.Lock()
_qdrant_client: QdrantClient | None = None

_model_lock = threading.Lock()
_embedding_model: Any | None = None

_reranker_lock = threading.Lock()
_reranker_model: Any | None = None

_collection_lock = threading.Lock()
_collection_ready = False


class VectorStoreUnavailable(Exception):
    """Domain error raised when the vector store cannot be reached or fails."""


class VectorDimensionMismatchError(RuntimeError):
    """Raised when an existing Qdrant collection has an incompatible vector size."""


def _redact_url_for_log(raw_url: str) -> str:
    """Return a URL string stripped of any embedded credentials or query parameters."""
    parsed = urlsplit(raw_url)
    host = parsed.hostname or ""
    if parsed.port:
        host = f"{host}:{parsed.port}"
    scheme = parsed.scheme or "https"
    return f"{scheme}://{host}" if host else "<redacted-qdrant-url>"


def _is_retryable_qdrant_error(exc: BaseException) -> bool:
    """Return True for transient network/server errors eligible for retry."""
    if isinstance(
        exc,
        (
            qdrant_exceptions.ResponseHandlingException,
            ConnectionError,
            TimeoutError,
            OSError,
        ),
    ):
        return True
    if isinstance(exc, qdrant_exceptions.UnexpectedResponse):
        status_code = getattr(exc, "status_code", None)
        return status_code is None or status_code == 429 or status_code >= 500
    return False


def _run_with_retry[T](operation_name: str, fn: Callable[[], T]) -> T:
    """Execute a Qdrant operation with exponential backoff retries on transient errors."""

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4.0),
        retry=retry_if_exception(_is_retryable_qdrant_error),
        before_sleep=before_sleep_log(logger, logging.WARNING),
    )
    def _execute() -> T:
        return fn()

    try:
        return _execute()
    except VectorDimensionMismatchError:
        raise
    except VectorStoreUnavailable:
        raise
    except Exception as exc:
        logger.exception("Qdrant operation '%s' failed", operation_name)
        raise VectorStoreUnavailable("Vector store operation failed.") from exc


def get_qdrant_client() -> QdrantClient:
    """Lazily create and cache the configured Qdrant client."""
    global _qdrant_client
    if _qdrant_client is not None:
        return _qdrant_client

    with _qdrant_lock:
        if _qdrant_client is not None:
            return _qdrant_client

        if settings.QDRANT_URL:
            safe_target = _redact_url_for_log(settings.QDRANT_URL)
            logger.info("Initializing Qdrant client for %s", safe_target)
            api_key = (
                settings.QDRANT_API_KEY.get_secret_value()
                if settings.QDRANT_API_KEY is not None
                else None
            )
            _qdrant_client = QdrantClient(
                url=settings.QDRANT_URL,
                api_key=api_key,
                timeout=settings.QDRANT_TIMEOUT_SECONDS,
            )
            return _qdrant_client

        if settings.ENVIRONMENT == "development":
            logger.warning(
                "QDRANT_URL is not configured; falling back to local Qdrant storage "
                "(development only)."
            )
            os.makedirs(settings.QDRANT_PATH, exist_ok=True)
            try:
                _qdrant_client = QdrantClient(path=settings.QDRANT_PATH)
                return _qdrant_client
            except Exception as exc:
                logger.exception("Failed to open local Qdrant storage at %s", settings.QDRANT_PATH)
                raise VectorStoreUnavailable(
                    "Local vector store is currently locked by another process. Please ensure only one backend instance is running."
                ) from exc

        raise VectorStoreUnavailable(
            "QDRANT_URL must be configured when ENVIRONMENT is not 'development'."
        )


def reset_qdrant_client() -> None:
    """Close and clear the cached Qdrant client and collection readiness state."""
    global _qdrant_client, _collection_ready
    with _qdrant_lock:
        client = _qdrant_client
        _qdrant_client = None
    with _collection_lock:
        _collection_ready = False
    if client is not None:
        try:
            client.close()
        except Exception:
            logger.debug("Ignored exception while closing Qdrant client", exc_info=True)


def get_embedding_model() -> SentenceTransformer:
    """Lazily load and cache the sentence-transformers embedding model (thread-safe)."""
    global _embedding_model
    if _embedding_model is not None:
        return _embedding_model  # type: ignore[return-value]

    with _model_lock:
        if _embedding_model is not None:
            return _embedding_model  # type: ignore[return-value]
        from sentence_transformers import SentenceTransformer

        logger.info("Loading embedding model '%s'", settings.EMBEDDING_MODEL)
        _embedding_model = SentenceTransformer(settings.EMBEDDING_MODEL)
        return _embedding_model  # type: ignore[return-value]


def get_embedding_dimension() -> int:
    """Return the vector dimension reported by the configured embedding model."""
    model = get_embedding_model()
    dimension = model.get_sentence_embedding_dimension()
    if dimension is None or int(dimension) <= 0:
        raise RuntimeError(
            f"Embedding model '{settings.EMBEDDING_MODEL}' returned invalid dimension: {dimension}"
        )
    return int(dimension)


def warmup_embedding_model() -> int:
    """Load the embedding model once and return its embedding dimension."""
    return get_embedding_dimension()


def _extract_collection_vector_size(collection_info: Any) -> int | None:
    """Extract configured dense vector size from Qdrant collection metadata."""
    params = getattr(getattr(collection_info, "config", None), "params", None)
    vectors = getattr(params, "vectors", None)
    if vectors is None:
        return None
    if hasattr(vectors, "size"):
        return int(vectors.size)
    if isinstance(vectors, dict):
        if "" in vectors and hasattr(vectors[""], "size"):
            return int(vectors[""].size)
        for vec_cfg in vectors.values():
            if hasattr(vec_cfg, "size"):
                return int(vec_cfg.size)
    return None


def _ensure_payload_indexes(client: QdrantClient, collection_name: str) -> None:
    """Create payload indexes required for fast filtered multi-tenant queries."""
    index_specs: tuple[tuple[str, qmodels.PayloadSchemaType], ...] = (
        ("workspace_id", qmodels.PayloadSchemaType.INTEGER),
        ("doc_id", qmodels.PayloadSchemaType.INTEGER),
        ("user_id", qmodels.PayloadSchemaType.INTEGER),
        ("source_type", qmodels.PayloadSchemaType.KEYWORD),
    )

    def _create_all() -> None:
        with warnings.catch_warnings():
            if not settings.QDRANT_URL:
                warnings.filterwarnings(
                    "ignore",
                    message="Payload indexes have no effect in the local Qdrant.*",
                    category=UserWarning,
                )
            for field_name, field_schema in index_specs:
                client.create_payload_index(
                    collection_name=collection_name,
                    field_name=field_name,
                    field_schema=field_schema,
                )

    _run_with_retry("create_payload_indexes", _create_all)


def ensure_collection_exists(force: bool = False) -> None:
    """Idempotently verify or create the Qdrant collection, dimension, and payload indexes."""
    global _collection_ready
    if _collection_ready and not force:
        return

    with _collection_lock:
        if _collection_ready and not force:
            return

        client = get_qdrant_client()
        collection_name = settings.QDRANT_COLLECTION
        expected_dim = get_embedding_dimension()

        collections_resp = _run_with_retry("get_collections", client.get_collections)
        exists = any(c.name == collection_name for c in collections_resp.collections)

        if not exists:
            logger.info(
                "Creating Qdrant collection '%s' with size=%d distance=COSINE",
                collection_name,
                expected_dim,
            )
            _run_with_retry(
                "create_collection",
                lambda: client.create_collection(
                    collection_name=collection_name,
                    vectors_config=qmodels.VectorParams(
                        size=expected_dim,
                        distance=qmodels.Distance.COSINE,
                    ),
                ),
            )
        else:
            info = _run_with_retry(
                "get_collection",
                lambda: client.get_collection(collection_name=collection_name),
            )
            existing_dim = _extract_collection_vector_size(info)
            if existing_dim is not None and existing_dim != expected_dim:
                raise VectorDimensionMismatchError(
                    f"Qdrant collection '{collection_name}' has vector size {existing_dim}, "
                    f"but embedding model '{settings.EMBEDDING_MODEL}' requires {expected_dim}. "
                    "Re-index documents into a compatible collection using "
                    "backend/scripts/reindex_to_qdrant_cloud.py."
                )

        _ensure_payload_indexes(client, collection_name)
        _collection_ready = True


def check_qdrant_ready() -> None:
    """Ping Qdrant without mutating state for readiness probes."""
    client = get_qdrant_client()
    client.get_collections()


def compute_content_hash(content: str) -> str:
    """Compute a deterministic SHA-256 hex digest for document text."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def deterministic_point_id(doc_id: int, chunk_index: int) -> str:
    """Compute a deterministic UUIDv5 point ID for a document chunk."""
    return str(uuid.uuid5(_CHUNK_ID_NAMESPACE, f"{doc_id}:{chunk_index}"))


def split_document_text(content: str) -> list[str]:
    """Split raw document text into overlapping chunks using standard RAG settings."""
    if not content or not content.strip():
        return []
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=600,
        chunk_overlap=60,
        length_function=len,
        separators=["\n\n", "\n", " ", ""],
    )
    return splitter.split_text(content)


def _infer_chunk_pages(content: str, chunks: list[str], source_type: str) -> list[int | None]:
    """Infer 1-based page numbers for PDF chunks from parser page markers."""
    if source_type != "pdf" or not chunks:
        return [None] * len(chunks)

    markers = [(m.start(), int(m.group(1))) for m in _PAGE_MARKER_RE.finditer(content)]
    if not markers:
        return [None] * len(chunks)

    pages: list[int | None] = []
    search_from = 0
    for chunk in chunks:
        pos = content.find(chunk, search_from)
        if pos == -1:
            pos = content.find(chunk)
        if pos != -1:
            search_from = max(0, pos + 1)

        inside_match = _PAGE_MARKER_RE.search(chunk)
        if inside_match:
            pages.append(int(inside_match.group(1)))
            continue

        if pos != -1:
            active_page: int | None = None
            for marker_pos, page_num in markers:
                if marker_pos <= pos:
                    active_page = page_num
                else:
                    break
            pages.append(active_page)
        else:
            pages.append(None)

    return pages


def _to_float_vector(raw_vector: Any) -> list[float]:
    """Normalize an embedding array or sequence into a Python list of floats."""
    seq = raw_vector.tolist() if hasattr(raw_vector, "tolist") else list(raw_vector)
    return [float(x) for x in seq]


def add_document_chunks(
    workspace_id: int,
    doc_id: int,
    doc_name: str,
    content: str,
    source_type: str,
    user_id: int,
    source_url: str | None = None,
    existing_content_hash: str | None = None,
) -> int:
    """Chunk, embed, and deterministically upsert document vectors with tenant isolation."""
    chunks = split_document_text(content)
    if not chunks:
        return 0
    if len(chunks) > settings.MAX_CHUNKS_PER_DOC:
        raise ValueError(
            f"Document exceeds maximum allowed chunks ({settings.MAX_CHUNKS_PER_DOC})."
        )

    content_hash = compute_content_hash(content)
    if existing_content_hash and existing_content_hash == content_hash:
        logger.info(
            "Skipping re-embedding for unchanged document doc_id=%s workspace_id=%s",
            doc_id,
            workspace_id,
        )
        return len(chunks)

    ensure_collection_exists()
    model = get_embedding_model()
    raw_embeddings = model.encode(
        chunks,
        batch_size=_EMBED_BATCH_SIZE,
        normalize_embeddings=True,
    )
    pages = _infer_chunk_pages(content, chunks, source_type)

    points: list[qmodels.PointStruct] = []
    for index, (chunk, raw_emb, page) in enumerate(
        zip(chunks, raw_embeddings, pages, strict=True)
    ):
        points.append(
            qmodels.PointStruct(
                id=deterministic_point_id(doc_id, index),
                vector=_to_float_vector(raw_emb),
                payload={
                    "user_id": user_id,
                    "workspace_id": workspace_id,
                    "doc_id": doc_id,
                    "doc_name": doc_name,
                    "source_type": source_type,
                    "source_url": source_url,
                    "text": chunk,
                    "chunk_index": index,
                    "page": page,
                },
            )
        )

    client = get_qdrant_client()
    collection_name = settings.QDRANT_COLLECTION

    for start in range(0, len(points), _UPSERT_BATCH_SIZE):
        batch = points[start : start + _UPSERT_BATCH_SIZE]

        def _upsert_batch(batch_points: list[qmodels.PointStruct] = batch) -> Any:
            return client.upsert(
                collection_name=collection_name,
                points=batch_points,
                wait=True,
            )

        _run_with_retry("upsert", _upsert_batch)

    return len(chunks)


def get_reranker_model() -> Any:
    """Lazily load and cache the cross-encoder reranker model when enabled."""
    global _reranker_model
    if _reranker_model is not None:
        return _reranker_model

    with _reranker_lock:
        if _reranker_model is None:
            from sentence_transformers import CrossEncoder

            logger.info("Loading cross-encoder reranker '%s'", settings.RERANKER_MODEL)
            _reranker_model = CrossEncoder(settings.RERANKER_MODEL)
        return _reranker_model


def rerank_chunks(
    query: str,
    chunks: list[dict[str, Any]],
    top_k: int,
) -> list[dict[str, Any]]:
    """Optionally rerank candidate chunks via CrossEncoder when ENABLE_RERANKER is active."""
    if not chunks:
        return []
    if not settings.ENABLE_RERANKER or len(chunks) <= 1:
        return chunks[:top_k]

    try:
        reranker = get_reranker_model()
        pairs = [(query, str(chunk.get("text") or "")) for chunk in chunks]
        raw_scores = reranker.predict(pairs)
        scores = raw_scores.tolist() if hasattr(raw_scores, "tolist") else list(raw_scores)
        rescored: list[dict[str, Any]] = []
        for chunk, r_score in zip(chunks, scores, strict=True):
            updated = dict(chunk)
            updated["rerank_score"] = float(r_score)
            rescored.append(updated)
        rescored.sort(key=lambda item: float(item.get("rerank_score", 0.0)), reverse=True)
        return rescored[:top_k]
    except Exception:
        logger.warning("Cross-encoder reranking failed; falling back to vector order", exc_info=True)
        return chunks[:top_k]


def search_workspace(
    workspace_id: int,
    query: str,
    user_id: int,
    top_k: int | None = None,
    score_threshold: float | None = None,
) -> list[dict[str, Any]]:
    """Run a tenant-isolated semantic search constrained to user_id and workspace_id."""
    if not query or not query.strip():
        return []

    effective_top_k = settings.RAG_TOP_K if top_k is None else top_k
    fetch_limit = max(effective_top_k * 3, 15) if settings.ENABLE_RERANKER else effective_top_k

    ensure_collection_exists()
    model = get_embedding_model()
    raw_query_vector = model.encode(
        query,
        batch_size=_EMBED_BATCH_SIZE,
        normalize_embeddings=True,
        show_progress_bar=False,
    )
    query_vector = _to_float_vector(raw_query_vector)
    threshold = (
        settings.QDRANT_SCORE_THRESHOLD if score_threshold is None else score_threshold
    )

    tenant_filter = qmodels.Filter(
        must=[
            qmodels.FieldCondition(
                key="user_id",
                match=qmodels.MatchValue(value=user_id),
            ),
            qmodels.FieldCondition(
                key="workspace_id",
                match=qmodels.MatchValue(value=workspace_id),
            ),
        ]
    )

    client = get_qdrant_client()
    response = _run_with_retry(
        "query_points",
        lambda: client.query_points(
            collection_name=settings.QDRANT_COLLECTION,
            query=query_vector,
            query_filter=tenant_filter,
            limit=fetch_limit,
            score_threshold=threshold,
        ),
    )

    results: list[dict[str, Any]] = []
    for hit in response.points:
        score = getattr(hit, "score", None)
        if score is not None and float(score) < threshold:
            continue
        payload = hit.payload or {}
        if payload.get("user_id") != user_id or payload.get("workspace_id") != workspace_id:
            continue
        results.append(
            {
                "score": float(score) if score is not None else 0.0,
                "text": payload.get("text", ""),
                "doc_id": payload.get("doc_id"),
                "doc_name": payload.get("doc_name", ""),
                "source_type": payload.get("source_type", ""),
                "source_url": payload.get("source_url"),
                "chunk_index": payload.get("chunk_index"),
                "page": payload.get("page"),
            }
        )

    return rerank_chunks(query, results, top_k=effective_top_k)


def delete_document_vectors(workspace_id: int, doc_id: int, user_id: int) -> None:
    """Delete all vectors belonging to a specific document within a user's workspace."""
    ensure_collection_exists()
    client = get_qdrant_client()
    doc_filter = qmodels.Filter(
        must=[
            qmodels.FieldCondition(
                key="user_id",
                match=qmodels.MatchValue(value=user_id),
            ),
            qmodels.FieldCondition(
                key="workspace_id",
                match=qmodels.MatchValue(value=workspace_id),
            ),
            qmodels.FieldCondition(
                key="doc_id",
                match=qmodels.MatchValue(value=doc_id),
            ),
        ]
    )
    _run_with_retry(
        "delete_document_vectors",
        lambda: client.delete(
            collection_name=settings.QDRANT_COLLECTION,
            points_selector=qmodels.FilterSelector(filter=doc_filter),
            wait=True,
        ),
    )


def delete_workspace_vectors(workspace_id: int, user_id: int) -> None:
    """Delete all vectors belonging to a user's workspace."""
    ensure_collection_exists()
    client = get_qdrant_client()
    workspace_filter = qmodels.Filter(
        must=[
            qmodels.FieldCondition(
                key="user_id",
                match=qmodels.MatchValue(value=user_id),
            ),
            qmodels.FieldCondition(
                key="workspace_id",
                match=qmodels.MatchValue(value=workspace_id),
            ),
        ]
    )
    _run_with_retry(
        "delete_workspace_vectors",
        lambda: client.delete(
            collection_name=settings.QDRANT_COLLECTION,
            points_selector=qmodels.FilterSelector(filter=workspace_filter),
            wait=True,
        ),
    )


def delete_user_vectors(user_id: int) -> None:
    """Delete all vectors belonging to a user across every workspace."""
    ensure_collection_exists()
    client = get_qdrant_client()
    user_filter = qmodels.Filter(
        must=[
            qmodels.FieldCondition(
                key="user_id",
                match=qmodels.MatchValue(value=user_id),
            ),
        ]
    )
    _run_with_retry(
        "delete_user_vectors",
        lambda: client.delete(
            collection_name=settings.QDRANT_COLLECTION,
            points_selector=qmodels.FilterSelector(filter=user_filter),
            wait=True,
        ),
    )


def cleanup_stuck_processing_documents(
    db: Session,
    max_age_minutes: int | None = None,
) -> int:
    """Mark stale processing documents as failed and purge any partial vectors."""
    from app.models import Document, Workspace

    age_minutes = (
        settings.PROCESSING_TIMEOUT_MINUTES if max_age_minutes is None else max_age_minutes
    )
    cutoff = datetime.now(UTC) - timedelta(minutes=age_minutes)

    stale_rows = (
        db.query(Document, Workspace.user_id)
        .join(Workspace, Document.workspace_id == Workspace.id)
        .filter(Document.status == "processing", Document.created_at <= cutoff)
        .all()
    )

    cleaned = 0
    for doc, owner_id in stale_rows:
        doc.status = "failed"
        doc.error_code = "PROCESSING_TIMEOUT"
        try:
            delete_document_vectors(
                workspace_id=doc.workspace_id,
                doc_id=doc.id,
                user_id=owner_id,
            )
        except Exception:
            logger.warning(
                "Best-effort vector cleanup failed for stale doc_id=%s",
                doc.id,
                exc_info=True,
            )
        cleaned += 1

    if cleaned > 0:
        db.commit()
        logger.warning("Marked %d stale 'processing' documents as failed", cleaned)

    return cleaned
