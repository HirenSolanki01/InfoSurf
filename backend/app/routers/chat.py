"""Workspace document, ingestion, and RAG chat endpoints."""

import json
import logging
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    Request,
    UploadFile,
    status,
)
from sqlalchemy.orm import Session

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
from app.services.document_parser import (
    parse_github_repo,
    parse_pdf,
    parse_web_url,
    parse_youtube_transcript,
)
from app.services.llm_service import generate_answer, resolve_provider_and_model
from app.services.rag_service import (
    add_document_chunks,
    delete_document_vectors,
    search_workspace,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/chat", tags=["chat"])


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

    delete_document_vectors(workspace_id, doc_id)
    db.delete(document)
    db.commit()


@router.post("/{workspace_id}/upload", response_model=DocumentResponse)
@limiter.limit("10/minute", key_func=get_user_rate_limit_key)
async def upload_document(
    request: Request,
    workspace_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Document:
    """Upload and index a PDF document into the workspace."""
    verify_workspace_owner(workspace_id, current_user.id, db)

    filename = file.filename or ""
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only PDF file uploads are currently supported.",
        )

    contents = await file.read()

    db_doc = Document(
        name=filename,
        source_type="pdf",
        status="processing",
        workspace_id=workspace_id,
    )
    db.add(db_doc)
    db.commit()
    db.refresh(db_doc)

    try:
        text_content = parse_pdf(contents)
        db_doc.content_text = text_content

        num_chunks = add_document_chunks(
            workspace_id=workspace_id,
            doc_id=db_doc.id,
            doc_name=filename,
            content=text_content,
            source_type="pdf",
        )

        db_doc.status = "active" if num_chunks > 0 else "failed"
        db.commit()
        db.refresh(db_doc)
        return db_doc

    except ValueError as ve:
        db_doc.status = "failed"
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(ve),
        ) from ve
    except Exception as exc:
        logger.exception("Failed to process uploaded PDF for doc_id=%s", db_doc.id)
        db_doc.status = "failed"
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to process PDF document.",
        ) from exc


@router.post("/{workspace_id}/add-link", response_model=list[DocumentResponse])
@limiter.limit("10/minute", key_func=get_user_rate_limit_key)
def add_link_source(
    request: Request,
    workspace_id: int,
    req: LinkImportRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[Document]:
    """Import a website, GitHub repository, or YouTube transcript into the workspace."""
    verify_workspace_owner(workspace_id, current_user.id, db)

    source_type = req.source_type
    url = req.url
    added_docs: list[Document] = []

    try:
        if source_type == "website":
            parsed_web = parse_web_url(url)
            web_title = parsed_web["title"]
            text_content = parsed_web["content"]
            web_url = parsed_web["url"]
            name = f"{web_title} (Web)"

            db_doc = Document(
                name=name,
                source_type="website",
                source_url=web_url,
                content_text=text_content,
                status="processing",
                workspace_id=workspace_id,
            )
            db.add(db_doc)
            db.commit()
            db.refresh(db_doc)

            add_document_chunks(
                workspace_id=workspace_id,
                doc_id=db_doc.id,
                doc_name=name,
                content=text_content,
                source_type="website",
                source_url=web_url,
            )
            db_doc.status = "active"
            db.commit()
            added_docs.append(db_doc)

        elif source_type == "youtube":
            parsed_yt = parse_youtube_transcript(url)
            yt_title = parsed_yt["title"]
            text_content = parsed_yt["content"]
            yt_url = parsed_yt["url"]
            name = f"{yt_title} (YouTube)"

            db_doc = Document(
                name=name,
                source_type="youtube",
                source_url=yt_url,
                content_text=text_content,
                status="processing",
                workspace_id=workspace_id,
            )
            db.add(db_doc)
            db.commit()
            db.refresh(db_doc)

            add_document_chunks(
                workspace_id=workspace_id,
                doc_id=db_doc.id,
                doc_name=name,
                content=text_content,
                source_type="youtube",
                source_url=yt_url,
            )
            db_doc.status = "active"
            db.commit()
            added_docs.append(db_doc)

        elif source_type == "github":
            repo_files = parse_github_repo(url)
            clean_url = url.strip().rstrip("/")
            repo_name = clean_url.split("/")[-1]
            repo_name = repo_name.removesuffix(".git")

            for file_obj in repo_files:
                doc_name = f"{repo_name}/{file_obj['name']}"
                file_content = file_obj["content"]

                db_doc = Document(
                    name=doc_name,
                    source_type="github",
                    source_url=url,
                    content_text=file_content,
                    status="processing",
                    workspace_id=workspace_id,
                )
                db.add(db_doc)
                db.commit()
                db.refresh(db_doc)

                add_document_chunks(
                    workspace_id=workspace_id,
                    doc_id=db_doc.id,
                    doc_name=doc_name,
                    content=file_content,
                    source_type="github",
                    source_url=url,
                )
                db_doc.status = "active"
                db.commit()
                added_docs.append(db_doc)

        return added_docs

    except ValueError as ve:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(ve),
        ) from ve
    except Exception as exc:
        logger.exception("Failed to process source link for workspace_id=%s", workspace_id)
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Failed to process source link.",
        ) from exc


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

    search_results = search_workspace(workspace_id, query_in.message, top_k=5)
    llm_output = generate_answer(
        query_in.message,
        search_results,
        provider=query_in.provider,
        model=query_in.model,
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
