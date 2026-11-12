"""Unified document ingestion pipeline with quota, dedup, batching, and background tasks."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.models import Document, Workspace
from app.services import document_parser
from app.services.rag_service import (
    VectorStoreUnavailable,
    add_document_chunks,
    compute_content_hash,
    delete_document_vectors,
    split_document_text,
)
from app.services.safe_http import (
    ResponseTooLargeError,
    SafeHTTPError,
    SSRFBlockedError,
    UnsupportedContentError,
    normalize_url,
    validate_and_resolve_url,
)
from app.services.secret_scanner import redact_secrets

logger = logging.getLogger(__name__)


class QuotaExceededError(ValueError):
    """Raised when workspace or account document quotas would be exceeded."""


def _classify_error_code(exc: BaseException) -> str:
    """Map an ingestion exception to a safe symbolic error code for client display."""
    if isinstance(exc, VectorStoreUnavailable):
        return "VECTOR_STORE_UNAVAILABLE"
    if isinstance(exc, SSRFBlockedError):
        return "SSRF_BLOCKED"
    if isinstance(exc, ResponseTooLargeError):
        return "PAYLOAD_TOO_LARGE"
    if isinstance(exc, UnsupportedContentError):
        return "UNSUPPORTED_CONTENT"
    if isinstance(exc, SafeHTTPError):
        return "FETCH_FAILED"
    if isinstance(exc, QuotaExceededError):
        return "QUOTA_EXCEEDED"
    if isinstance(exc, ValueError):
        msg = str(exc).lower()
        if "maximum allowed chunks" in msg:
            return "TOO_MANY_CHUNKS"
        if "empty" in msg or "could not extract" in msg:
            return "EMPTY_CONTENT"
        return "INVALID_DOCUMENT"
    return "INGESTION_FAILED"


def check_ingestion_quota(
    db: Session,
    workspace_id: int,
    user_id: int,
    additional_docs: int = 1,
) -> None:
    """Ensure workspace and total user document counts stay within configured quotas."""
    ws_count = db.query(Document.id).filter(Document.workspace_id == workspace_id).count()
    if ws_count + additional_docs > settings.MAX_DOCS_PER_WORKSPACE:
        raise QuotaExceededError(
            f"Workspace document limit ({settings.MAX_DOCS_PER_WORKSPACE}) reached."
        )

    user_count = (
        db.query(Document.id)
        .join(Workspace, Document.workspace_id == Workspace.id)
        .filter(Workspace.user_id == user_id)
        .count()
    )
    if user_count + additional_docs > settings.MAX_DOCS_PER_USER:
        raise QuotaExceededError(
            f"Account document limit ({settings.MAX_DOCS_PER_USER}) reached."
        )


def _best_effort_delete_vectors(workspace_id: int, doc_id: int, user_id: int) -> None:
    """Remove any partially upserted vectors without masking the triggering failure."""
    try:
        delete_document_vectors(workspace_id=workspace_id, doc_id=doc_id, user_id=user_id)
    except Exception:
        logger.warning(
            "Best-effort vector cleanup failed for doc_id=%s workspace_id=%s",
            doc_id,
            workspace_id,
            exc_info=True,
        )


def _mark_document_failed(
    db: Session,
    db_doc: Document,
    workspace_id: int,
    user_id: int,
    error_code: str,
) -> None:
    """Persist failed document state with safe error_code and purge partial vectors."""
    db_doc.status = "failed"
    db_doc.error_code = error_code
    db.commit()
    _best_effort_delete_vectors(workspace_id, db_doc.id, user_id)


def ingest_document(
    db: Session,
    *,
    doc_id: int,
    workspace_id: int,
    user_id: int,
    text_content: str,
    doc_name: str | None = None,
    source_url: str | None = None,
    allow_dedup: bool = True,
    commit: bool = True,
) -> Document:
    """Index extracted text into SQL + Qdrant for an existing Document row."""
    db_doc = (
        db.query(Document)
        .filter(Document.id == doc_id, Document.workspace_id == workspace_id)
        .first()
    )
    if db_doc is None:
        raise ValueError(f"Document {doc_id} not found for ingestion.")

    redacted_text, _redactions = redact_secrets(text_content)
    if not redacted_text.strip():
        _mark_document_failed(db, db_doc, workspace_id, user_id, "EMPTY_CONTENT")
        return db_doc

    content_hash = compute_content_hash(redacted_text)
    if allow_dedup:
        duplicate = (
            db.query(Document)
            .filter(
                Document.workspace_id == workspace_id,
                Document.content_hash == content_hash,
                Document.status == "active",
                Document.id != db_doc.id,
            )
            .first()
        )
        if duplicate is not None:
            logger.info(
                "Deduplicated unchanged content doc_id=%s -> existing doc_id=%s",
                db_doc.id,
                duplicate.id,
            )
            db.delete(db_doc)
            if commit:
                db.commit()
            return duplicate

    chunks = split_document_text(redacted_text)
    if not chunks:
        _mark_document_failed(db, db_doc, workspace_id, user_id, "EMPTY_CONTENT")
        return db_doc
    if len(chunks) > settings.MAX_CHUNKS_PER_DOC:
        _mark_document_failed(db, db_doc, workspace_id, user_id, "TOO_MANY_CHUNKS")
        return db_doc

    if doc_name:
        db_doc.name = doc_name
    if source_url is not None:
        db_doc.source_url = source_url

    previous_hash = db_doc.content_hash if db_doc.status == "active" else None
    db_doc.content_text = redacted_text
    db_doc.content_hash = content_hash

    try:
        num_chunks = add_document_chunks(
            workspace_id=workspace_id,
            doc_id=db_doc.id,
            doc_name=db_doc.name,
            content=redacted_text,
            source_type=db_doc.source_type,
            user_id=user_id,
            source_url=db_doc.source_url,
            existing_content_hash=previous_hash,
        )
        if num_chunks <= 0:
            db_doc.status = "failed"
            db_doc.error_code = "EMPTY_CONTENT"
            _best_effort_delete_vectors(workspace_id, db_doc.id, user_id)
        else:
            db_doc.status = "active"
            db_doc.error_code = None
    except Exception as exc:
        error_code = _classify_error_code(exc)
        logger.warning(
            "Document ingestion failed doc_id=%s workspace_id=%s error_code=%s",
            db_doc.id,
            workspace_id,
            error_code,
            exc_info=isinstance(exc, Exception),
        )
        db_doc.status = "failed"
        db_doc.error_code = error_code
        _best_effort_delete_vectors(workspace_id, db_doc.id, user_id)

    if commit:
        db.commit()
        if db_doc in db:
            db.refresh(db_doc)
    return db_doc


def prepare_pdf_document(
    db: Session,
    *,
    workspace_id: int,
    user_id: int,
    raw_filename: str,
    file_bytes: bytes,
) -> Document:
    """Synchronously validate a PDF upload and create a processing Document row."""
    check_ingestion_quota(db, workspace_id, user_id, additional_docs=1)
    safe_name = document_parser.validate_pdf_upload(file_bytes, raw_filename)

    db_doc = Document(
        name=safe_name,
        source_type="pdf",
        status="processing",
        workspace_id=workspace_id,
    )
    db.add(db_doc)
    db.commit()
    db.refresh(db_doc)
    return db_doc


def process_pdf_background(
    session_factory: sessionmaker[Session],
    *,
    doc_id: int,
    workspace_id: int,
    user_id: int,
    file_bytes: bytes,
) -> None:
    """Background worker extracting PDF text and indexing vectors."""
    db = session_factory()
    try:
        db_doc = (
            db.query(Document)
            .filter(Document.id == doc_id, Document.workspace_id == workspace_id)
            .first()
        )
        if db_doc is None:
            return
        try:
            text_content = document_parser.parse_pdf(file_bytes)
        except Exception as exc:  # noqa: BLE001
            _mark_document_failed(db, db_doc, workspace_id, user_id, _classify_error_code(exc))
            return

        ingest_document(
            db,
            doc_id=doc_id,
            workspace_id=workspace_id,
            user_id=user_id,
            text_content=text_content,
            allow_dedup=True,
        )
    finally:
        db.close()


def prepare_link_documents(
    db: Session,
    *,
    workspace_id: int,
    user_id: int,
    source_type: str,
    raw_url: str,
) -> tuple[list[Document], int | None, str]:
    """Validate URL/SSRF constraints, check URL dedup, and create a processing placeholder."""
    if source_type == "website":
        canonical_url, hostname, _port, _ips = validate_and_resolve_url(raw_url)
        display_name = f"{hostname} (Web)"
    elif source_type == "youtube":
        video_id = document_parser.extract_youtube_video_id(raw_url)
        if not video_id:
            raise ValueError("Could not extract a valid YouTube Video ID from URL.")
        canonical_url = f"https://www.youtube.com/watch?v={video_id}"
        validate_and_resolve_url(canonical_url)
        display_name = f"YouTube Video ({video_id}) (YouTube)"
    elif source_type == "github":
        owner, repo, canonical_url = document_parser.validate_github_repo_url(raw_url)
        validate_and_resolve_url(canonical_url)
        display_name = f"{owner}/{repo} (GitHub)"
    else:
        raise ValueError(f"Unsupported source type: {source_type}")

    normalized = normalize_url(canonical_url)
    existing_docs = (
        db.query(Document)
        .filter(
            Document.workspace_id == workspace_id,
            Document.source_type == source_type,
            Document.source_url == normalized,
            Document.status == "active",
        )
        .all()
    )
    if existing_docs:
        return existing_docs, None, normalized

    check_ingestion_quota(db, workspace_id, user_id, additional_docs=1)

    placeholder = Document(
        name=display_name,
        source_type=source_type,
        source_url=normalized,
        status="processing",
        workspace_id=workspace_id,
    )
    db.add(placeholder)
    db.commit()
    db.refresh(placeholder)
    return [placeholder], placeholder.id, normalized


def _process_github_repo_background(
    db: Session,
    *,
    placeholder: Document,
    workspace_id: int,
    user_id: int,
    source_url: str,
) -> None:
    """Fetch GitHub archive, batch-create file rows, and index them with partial-failure reporting."""
    try:
        repo_files = document_parser.parse_github_repo(source_url)
    except Exception as exc:  # noqa: BLE001
        _mark_document_failed(db, placeholder, workspace_id, user_id, _classify_error_code(exc))
        return

    clean_repo_url = source_url.rstrip("/")
    repo_name = clean_repo_url.split("/")[-1].removesuffix(".git")

    # Enforce remaining quota before creating child document rows
    existing_count = (
        db.query(Document.id)
        .filter(Document.workspace_id == workspace_id, Document.id != placeholder.id)
        .count()
    )
    user_count = (
        db.query(Document.id)
        .join(Workspace, Document.workspace_id == Workspace.id)
        .filter(Workspace.user_id == user_id, Document.id != placeholder.id)
        .count()
    )
    if (
        existing_count + len(repo_files) > settings.MAX_DOCS_PER_WORKSPACE
        or user_count + len(repo_files) > settings.MAX_DOCS_PER_USER
    ):
        _mark_document_failed(db, placeholder, workspace_id, user_id, "QUOTA_EXCEEDED")
        return

    # Batch-create child Document rows in a single commit
    created_docs: list[tuple[Document, str]] = []
    seen_hashes: set[str] = set()
    existing_active_hashes = {
        row[0]
        for row in db.query(Document.content_hash)
        .filter(
            Document.workspace_id == workspace_id,
            Document.status == "active",
            Document.content_hash.isnot(None),
        )
        .all()
    }

    for file_obj in repo_files:
        file_content = file_obj["content"]
        content_hash = compute_content_hash(file_content)
        if content_hash in seen_hashes or content_hash in existing_active_hashes:
            continue
        seen_hashes.add(content_hash)
        child_doc = Document(
            name=f"{repo_name}/{file_obj['name']}",
            source_type="github",
            source_url=source_url,
            content_text=file_content,
            content_hash=content_hash,
            status="processing",
            workspace_id=workspace_id,
        )
        db.add(child_doc)
        created_docs.append((child_doc, file_content))

    db.delete(placeholder)
    db.commit()

    if not created_docs:
        return

    for child_doc, _content in created_docs:
        db.refresh(child_doc)

    # Index each file and batch-commit status updates together
    failed_count = 0
    for child_doc, file_content in created_docs:
        result_doc = ingest_document(
            db,
            doc_id=child_doc.id,
            workspace_id=workspace_id,
            user_id=user_id,
            text_content=file_content,
            allow_dedup=False,
            commit=False,
        )
        if result_doc.status != "active":
            failed_count += 1

    db.commit()
    if failed_count > 0:
        logger.warning(
            "GitHub import for %s finished with partial failures: %d/%d failed",
            source_url,
            failed_count,
            len(created_docs),
        )


def process_link_background(
    session_factory: sessionmaker[Session],
    *,
    doc_id: int,
    workspace_id: int,
    user_id: int,
    source_type: str,
    source_url: str,
) -> None:
    """Background worker fetching website, YouTube, or GitHub sources and indexing chunks."""
    db = session_factory()
    try:
        placeholder = (
            db.query(Document)
            .filter(Document.id == doc_id, Document.workspace_id == workspace_id)
            .first()
        )
        if placeholder is None:
            return

        if source_type == "github":
            _process_github_repo_background(
                db,
                placeholder=placeholder,
                workspace_id=workspace_id,
                user_id=user_id,
                source_url=source_url,
            )
            return

        try:
            if source_type == "website":
                parsed_web = document_parser.parse_web_url(source_url)
                fetched_name = f"{parsed_web['title']} (Web)"
                fetched_content = parsed_web["content"]
                fetched_url = normalize_url(parsed_web["url"])
            elif source_type == "youtube":
                parsed_yt = document_parser.parse_youtube_transcript(source_url)
                fetched_name = f"{parsed_yt['title']} (YouTube)"
                fetched_content = parsed_yt["content"]
                fetched_url = normalize_url(parsed_yt["url"])
            else:
                raise ValueError(f"Unsupported source type: {source_type}")
        except Exception as exc:  # noqa: BLE001
            _mark_document_failed(db, placeholder, workspace_id, user_id, _classify_error_code(exc))
            return

        ingest_document(
            db,
            doc_id=doc_id,
            workspace_id=workspace_id,
            user_id=user_id,
            doc_name=fetched_name,
            source_url=fetched_url,
            text_content=fetched_content,
            allow_dedup=True,
        )
    finally:
        db.close()


def prepare_retry_document(
    db: Session,
    *,
    workspace_id: int,
    doc_id: int,
) -> tuple[Document, dict[str, Any]]:
    """Validate retry eligibility for a failed document and reset it to processing."""
    doc = (
        db.query(Document)
        .filter(Document.id == doc_id, Document.workspace_id == workspace_id)
        .first()
    )
    if doc is None:
        raise LookupError("Document not found.")
    if doc.status != "failed":
        raise ValueError("Only failed documents can be retried.")

    if doc.content_text and doc.content_text.strip():
        job_spec: dict[str, Any] = {
            "mode": "reembed",
            "doc_id": doc.id,
            "workspace_id": workspace_id,
            "text_content": doc.content_text,
        }
    elif doc.source_type in ("website", "youtube", "github") and doc.source_url:
        job_spec = {
            "mode": "refetch",
            "doc_id": doc.id,
            "workspace_id": workspace_id,
            "source_type": doc.source_type,
            "source_url": doc.source_url,
        }
    else:
        raise ValueError("Cannot retry a PDF that failed before text extraction; please re-upload it.")

    doc.status = "processing"
    doc.error_code = None
    db.commit()
    db.refresh(doc)
    return doc, job_spec


def process_retry_background(
    session_factory: sessionmaker[Session],
    *,
    user_id: int,
    job_spec: dict[str, Any],
) -> None:
    """Execute a document retry job in a background task."""
    if job_spec["mode"] == "reembed":
        db = session_factory()
        try:
            ingest_document(
                db,
                doc_id=job_spec["doc_id"],
                workspace_id=job_spec["workspace_id"],
                user_id=user_id,
                text_content=job_spec["text_content"],
                allow_dedup=False,
            )
        finally:
            db.close()
    else:
        process_link_background(
            session_factory,
            doc_id=job_spec["doc_id"],
            workspace_id=job_spec["workspace_id"],
            user_id=user_id,
            source_type=job_spec["source_type"],
            source_url=job_spec["source_url"],
        )
