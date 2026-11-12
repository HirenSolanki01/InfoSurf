"""Settings discovery endpoints exposing only non-secret server allowlists."""

from fastapi import APIRouter, Depends

from app.config import settings
from app.models import User
from app.routers.auth import get_current_user
from app.schemas import ProvidersResponse

router = APIRouter(prefix="/api/settings", tags=["settings"])


@router.get("/providers", response_model=ProvidersResponse)
def list_allowed_providers(
    _current_user: User = Depends(get_current_user),
) -> ProvidersResponse:
    """Return the server-allowlisted LLM providers and models (never secrets)."""
    return ProvidersResponse(
        default_provider=settings.LLM_PROVIDER,
        providers=settings.get_allowed_models(),
    )
