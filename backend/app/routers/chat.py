"""Workspace document, ingestion, retry, and RAG chat endpoints."""

import json
import logging
from typing import Any

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.database import get_db
from app.limiter import get_user_rate_limit_key, limiter
from app.models import ChatMessage, Document, User, Workspace
from app.routers.auth import get_current_user
from app.schemas import (
    ChatMessageResponse,
    ChatQuery,
    DocumentContentResponse,
    DocumentResponse,
    LinkImportRequest,
)
from app.services import ingestion_service
from app.services.llm_service import generate_answer, resolve_provider_and_model
from app.services.rag_service import (
    VectorStoreUnavailable,
    delete_document_vectors,
    search_workspace,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/chat", tags=["chat"])


def _background_session_factory(db: Session) -> sessionmaker[Session]:
    """Create a fresh Session factory bound to the same database engine."""
    return sessionmaker(autocommit=False, autoflush=False, bind=db.get_bind())


def verify_workspace_owner(workspace_id: int, user_id: int, db: Session) -> Workspace:
    """Verify that the workspace exists and belongs to the authenticated user."""
    workspace = (
        db.query(Workspace)
        .filter(Workspace.id == workspace_id, Workspace.user_id == user_id)
        .first()
    )
    if not workspace:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or unauthorized.",
        )
    return workspace


@router.get("/{workspace_id}/documents", response_model=list[DocumentResponse])
def get_workspace_documents(
    workspace_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[Document]:
    """List documents in a workspace owned by the current user."""
    verify_workspace_owner(workspace_id, current_user.id, db)
    return db.query(Document).filter(Document.workspace_id == workspace_id).all()


@router.get("/{workspace_id}/documents/{doc_id}/content", response_model=DocumentContentResponse)
def get_document_content(
    workspace_id: int,
    doc_id: int,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=10000, ge=1, le=50000),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DocumentContentResponse:
    """Return paginated/truncated extracted text for a document owned by the current user."""
    verify_workspace_owner(workspace_id, current_user.id, db)

    document = (
        db.query(Document)
        .filter(Document.id == doc_id, Document.workspace_id == workspace_id)
        .first()
    )
    if not document:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    full_text = document.content_text or ""
    total_chars = len(full_text)
    sliced = full_text[offset : offset + limit]
    truncated = (offset + len(sliced)) < total_chars

    return DocumentContentResponse(
        id=document.id,
        name=document.name,
        content=sliced,
        total_chars=total_chars,
        offset=offset,
        limit=limit,
        truncated=truncated,
    )


@router.delete("/{workspace_id}/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workspace_document(
    workspace_id: int,
    doc_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """Delete a workspace document and its vectors."""
    verify_workspace_owner(workspace_id, current_user.id, db)

    document = (
        db.query(Document)
        .filter(Document.id == doc_id, Document.workspace_id == workspace_id)
        .first()
    )
    if not document:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        )

    try:
        delete_document_vectors(workspace_id, doc_id, user_id=current_user.id)
    except VectorStoreUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Vector store is temporarily unavailable. Please try again later.",
        ) from exc

    db.delete(document)
    db.commit()


@router.post(
    "/{workspace_id}/upload",
    response_model=DocumentResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit("10/minute", key_func=get_user_rate_limit_key)
def upload_document(
    request: Request,
    workspace_id: int,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Document:
    """Validate an uploaded PDF and queue asynchronous background indexing."""
    verify_workspace_owner(workspace_id, current_user.id, db)

    max_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024
    contents = file.file.read(max_bytes + 1)
    if len(contents) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"PDF exceeds maximum upload size of {settings.MAX_UPLOAD_MB} MB.",
        )

    try:
        db_doc = ingestion_service.prepare_pdf_document(
            db,
            workspace_id=workspace_id,
            user_id=current_user.id,
            raw_filename=file.filename or "",
            file_bytes=contents,
        )
    except ValueError as ve:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(ve),
        ) from ve
    except Exception as exc:
        logger.exception("Failed to queue uploaded PDF for workspace_id=%s", workspace_id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to queue PDF document.",
        ) from exc

    session_factory = _background_session_factory(db)
    background_tasks.add_task(
        ingestion_service.process_pdf_background,
        session_factory,
        doc_id=db_doc.id,
        workspace_id=workspace_id,
        user_id=current_user.id,
        file_bytes=contents,
    )
    return db_doc


@router.post(
    "/{workspace_id}/add-link",
    response_model=list[DocumentResponse],
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit("10/minute", key_func=get_user_rate_limit_key)
def add_link_source(
    request: Request,
    workspace_id: int,
    req: LinkImportRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[Document]:
    """Validate a website, GitHub, or YouTube URL and queue background ingestion."""
    verify_workspace_owner(workspace_id, current_user.id, db)

    try:
        docs, queued_doc_id, canonical_url = ingestion_service.prepare_link_documents(
            db,
            workspace_id=workspace_id,
            user_id=current_user.id,
            source_type=req.source_type,
            raw_url=req.url,
        )
    except ValueError as ve:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(ve),
        ) from ve
    except Exception as exc:
        logger.exception("Failed to queue source link for workspace_id=%s", workspace_id)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to queue source link.",
        ) from exc

    if queued_doc_id is not None:
        session_factory = _background_session_factory(db)
        background_tasks.add_task(
            ingestion_service.process_link_background,
            session_factory,
            doc_id=queued_doc_id,
            workspace_id=workspace_id,
            user_id=current_user.id,
            source_type=req.source_type,
            source_url=canonical_url,
        )

    return docs


@router.post(
    "/{workspace_id}/documents/{doc_id}/retry",
    response_model=DocumentResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
@limiter.limit("10/minute", key_func=get_user_rate_limit_key)
def retry_document_ingestion(
    request: Request,
    workspace_id: int,
    doc_id: int,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Document:
    """Retry ingestion for a failed document in a workspace owned by the current user."""
    verify_workspace_owner(workspace_id, current_user.id, db)

    try:
        doc, job_spec = ingestion_service.prepare_retry_document(
            db,
            workspace_id=workspace_id,
            doc_id=doc_id,
        )
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found.",
        ) from exc
    except ValueError as ve:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(ve),
        ) from ve

    session_factory = _background_session_factory(db)
    background_tasks.add_task(
        ingestion_service.process_retry_background,
        session_factory,
        user_id=current_user.id,
        job_spec=job_spec,
    )
    return doc


@router.post("/{workspace_id}/query")
@limiter.limit("30/minute", key_func=get_user_rate_limit_key)
def chat_query(
    request: Request,
    workspace_id: int,
    query_in: ChatQuery,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Query indexed workspace documents and persist the Q&A turn."""
    verify_workspace_owner(workspace_id, current_user.id, db)

    try:
        resolve_provider_and_model(query_in.provider, query_in.model)
    except ValueError as ve:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(ve),
        ) from ve

    try:
        search_results = search_workspace(
            workspace_id,
            query_in.message,
            user_id=current_user.id,
            top_k=5,
        )
    except VectorStoreUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Vector store is temporarily unavailable. Please try again later.",
        ) from exc

    has_documents = (
        db.query(Document.id)
        .filter(Document.workspace_id == workspace_id, Document.status == "active")
        .first()
        is not None
    )
    llm_output = generate_answer(
        query_in.message,
        search_results,
        provider=query_in.provider,
        model=query_in.model,
        has_documents=has_documents,
    )

    answer_text = llm_output["content"]
    citations_list = llm_output["citations"]

    user_msg = ChatMessage(
        workspace_id=workspace_id,
        role="user",
        content=query_in.message,
    )
    assistant_msg = ChatMessage(
        workspace_id=workspace_id,
        role="assistant",
        content=answer_text,
        citations=json.dumps(citations_list),
    )
    db.add(user_msg)
    db.add(assistant_msg)
    db.commit()

    return {
        "answer": answer_text,
        "citations": citations_list,
    }


@router.get("/{workspace_id}/history", response_model=list[ChatMessageResponse])
def get_chat_history(
    workspace_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ChatMessage]:
    """Return chronological chat history for a workspace owned by the current user."""
    verify_workspace_owner(workspace_id, current_user.id, db)
    return (
        db.query(ChatMessage)
        .filter(ChatMessage.workspace_id == workspace_id)
        .order_by(ChatMessage.created_at.asc())
        .all()
    )
