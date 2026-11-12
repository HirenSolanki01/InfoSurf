"""Workspace CRUD endpoints with vector store cleanup on deletion."""

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import User, Workspace
from app.routers.auth import get_current_user
from app.schemas import WorkspaceCreate, WorkspaceResponse
from app.services.rag_service import VectorStoreUnavailable, delete_workspace_vectors

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/workspaces", tags=["workspaces"])


@router.get("", response_model=list[WorkspaceResponse])
def list_workspaces(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[Workspace]:
    """List workspaces owned by the authenticated user."""
    return db.query(Workspace).filter(Workspace.user_id == current_user.id).all()


@router.post("", response_model=WorkspaceResponse, status_code=status.HTTP_201_CREATED)
def create_workspace(
    workspace_in: WorkspaceCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Workspace:
    """Create a new workspace owned by the authenticated user."""
    existing = (
        db.query(Workspace)
        .filter(
            Workspace.name == workspace_in.name,
            Workspace.user_id == current_user.id,
        )
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A workspace with this name already exists.",
        )

    db_workspace = Workspace(name=workspace_in.name, user_id=current_user.id)
    db.add(db_workspace)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A workspace with this name already exists.",
        ) from exc
    db.refresh(db_workspace)
    return db_workspace


@router.delete("/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workspace(
    workspace_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """Delete a workspace along with all associated SQL records and vector points."""
    workspace = (
        db.query(Workspace)
        .filter(
            Workspace.id == workspace_id,
            Workspace.user_id == current_user.id,
        )
        .first()
    )
    if not workspace:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found or unauthorized.",
        )

    try:
        delete_workspace_vectors(workspace_id=workspace_id, user_id=current_user.id)
    except VectorStoreUnavailable as exc:
        logger.warning(
            "Workspace deletion aborted because vector store is unavailable workspace_id=%s",
            workspace_id,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Vector store is temporarily unavailable. Please try again later.",
        ) from exc

    db.delete(workspace)
    db.commit()
