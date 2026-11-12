"""Rebuild Qdrant Cloud vectors idempotently from SQL Document rows.

Local Qdrant vector directories are never copied directly; this script reads
stored document text from SQL, re-chunks and re-embeds it, and deterministically
upserts vectors into the configured Qdrant collection.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import settings  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.models import Document, Workspace  # noqa: E402
from app.services import rag_service  # noqa: E402

logger = logging.getLogger("infosurf.reindex")


def _configure_logging() -> None:
    """Configure concise progress logging without exposing secrets."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _read_checkpoint(checkpoint_path: Path | None) -> int:
    """Read last completed document ID from checkpoint file, or 0 if absent."""
    if checkpoint_path is None or not checkpoint_path.exists():
        return 0
    raw = checkpoint_path.read_text(encoding="utf-8").strip()
    return int(raw) if raw.isdigit() else 0


def _write_checkpoint(checkpoint_path: Path | None, doc_id: int) -> None:
    """Persist last completed document ID for resumable runs."""
    if checkpoint_path is not None:
        checkpoint_path.write_text(str(doc_id), encoding="utf-8")


def reindex_documents(
    *,
    dry_run: bool = False,
    workspace_id: int | None = None,
    start_after_doc_id: int = 0,
    checkpoint_file: Path | None = None,
) -> dict[str, int]:
    """Re-chunk, re-embed, and upsert all SQL documents with non-empty content_text."""
    effective_start_id = max(start_after_doc_id, _read_checkpoint(checkpoint_file))

    if not dry_run:
        if not settings.QDRANT_URL:
            logger.warning(
                "QDRANT_URL is not set; indexing into development Qdrant storage instead."
            )
        rag_service.warmup_embedding_model()
        rag_service.ensure_collection_exists(force=True)

    db = SessionLocal()
    stats = {"scanned": 0, "indexed": 0, "skipped_empty": 0, "chunks": 0, "failed": 0}
    try:
        query = (
            db.query(Document, Workspace.user_id)
            .join(Workspace, Document.workspace_id == Workspace.id)
            .filter(Document.content_text.isnot(None), Document.id > effective_start_id)
            .order_by(Document.id.asc())
        )
        if workspace_id is not None:
            query = query.filter(Document.workspace_id == workspace_id)

        rows = query.all()
        total = len(rows)
        logger.info(
            "Found %d document(s) to process (collection='%s', start_after_id=%d, dry_run=%s)",
            total,
            settings.QDRANT_COLLECTION,
            effective_start_id,
            dry_run,
        )

        for idx, (doc, owner_id) in enumerate(rows, start=1):
            stats["scanned"] += 1
            text = doc.content_text or ""
            chunks = rag_service.split_document_text(text)
            if not chunks:
                stats["skipped_empty"] += 1
                logger.info(
                    "[%d/%d] Skipping empty doc_id=%s workspace_id=%s",
                    idx,
                    total,
                    doc.id,
                    doc.workspace_id,
                )
                if not dry_run:
                    _write_checkpoint(checkpoint_file, doc.id)
                continue

            if dry_run:
                stats["indexed"] += 1
                stats["chunks"] += len(chunks)
                logger.info(
                    "[%d/%d] [DRY-RUN] Would re-index doc_id=%s workspace_id=%s chunks=%d",
                    idx,
                    total,
                    doc.id,
                    doc.workspace_id,
                    len(chunks),
                )
                continue

            try:
                upserted = rag_service.add_document_chunks(
                    workspace_id=doc.workspace_id,
                    doc_id=doc.id,
                    doc_name=doc.name,
                    content=text,
                    source_type=doc.source_type,
                    user_id=owner_id,
                    source_url=doc.source_url,
                    existing_content_hash=None,
                )
                doc.content_hash = rag_service.compute_content_hash(text)
                doc.status = "active" if upserted > 0 else "failed"
                doc.error_code = None if upserted > 0 else "EMPTY_CONTENT"
                db.commit()

                stats["indexed"] += 1
                stats["chunks"] += upserted
                _write_checkpoint(checkpoint_file, doc.id)
                logger.info(
                    "[%d/%d] Indexed doc_id=%s workspace_id=%s chunks=%d",
                    idx,
                    total,
                    doc.id,
                    doc.workspace_id,
                    upserted,
                )
            except Exception:
                db.rollback()
                stats["failed"] += 1
                logger.exception(
                    "[%d/%d] Failed to index doc_id=%s workspace_id=%s",
                    idx,
                    total,
                    doc.id,
                    doc.workspace_id,
                )
    finally:
        db.close()

    logger.info(
        "Re-index complete: scanned=%d indexed=%d chunks=%d skipped_empty=%d failed=%d",
        stats["scanned"],
        stats["indexed"],
        stats["chunks"],
        stats["skipped_empty"],
        stats["failed"],
    )
    return stats


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for Qdrant Cloud re-indexing."""
    _configure_logging()
    parser = argparse.ArgumentParser(
        description="Idempotently re-index SQL documents into Qdrant Cloud."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect SQL documents and count chunks without calling Qdrant.",
    )
    parser.add_argument(
        "--workspace-id",
        type=int,
        default=None,
        help="Optional workspace ID to filter re-indexing.",
    )
    parser.add_argument(
        "--start-after-doc-id",
        type=int,
        default=0,
        help="Resume re-indexing strictly after this Document ID.",
    )
    parser.add_argument(
        "--checkpoint-file",
        type=Path,
        default=None,
        help="Optional path to save/resume the last processed Document ID.",
    )

    args = parser.parse_args(argv)
    stats = reindex_documents(
        dry_run=args.dry_run,
        workspace_id=args.workspace_id,
        start_after_doc_id=args.start_after_doc_id,
        checkpoint_file=args.checkpoint_file,
    )
    return 1 if stats["failed"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
