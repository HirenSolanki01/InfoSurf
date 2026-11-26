"""User settings endpoints for server-allowlisted LLM providers and encrypted BYOK keys."""

import logging
from typing import Literal

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import User, UserLLMKey
from app.routers.auth import get_current_user
from app.schemas import (
    ProvidersResponse,
    UserApiKeyStatusResponse,
    UserApiKeyUpdate,
)
from app.security import decrypt_user_secret, encrypt_user_secret, mask_api_key
from app.services.llm_service import get_validated_ollama_base_url

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _is_server_provider_configured(provider_name: str) -> bool:
    """Return True when the server environment already supplies credentials/URL for a provider."""
    if provider_name == "local":
        return True
    if provider_name == "ollama":
        try:
            get_validated_ollama_base_url()
            return True
        except ValueError:
            return False
    if provider_name == "gemini":
        return bool(settings.GEMINI_API_KEY and settings.GEMINI_API_KEY.get_secret_value().strip())
    if provider_name == "openai":
        return bool(settings.OPENAI_API_KEY and settings.OPENAI_API_KEY.get_secret_value().strip())
    if provider_name == "groq":
        return bool(settings.GROQ_API_KEY and settings.GROQ_API_KEY.get_secret_value().strip())
    return False


def resolve_user_api_key(db: Session, user_id: int, provider: str | None) -> str | None:
    """Decrypt and return the user's stored API key for gemini/openai/groq, or None."""
    normalized = (provider or "").strip().lower()
    if normalized not in {"gemini", "openai", "groq"}:
        return None
    record = (
        db.query(UserLLMKey)
        .filter(UserLLMKey.user_id == user_id, UserLLMKey.provider == normalized)
        .first()
    )
    if record is None:
        return None
    try:
        return decrypt_user_secret(record.encrypted_api_key)
    except ValueError:
        logger.warning(
            "Stored API key for user_id=%s provider=%s failed integrity check",
            user_id,
            normalized,
        )
        return None


@router.get("/providers", response_model=ProvidersResponse)
def list_allowed_providers(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProvidersResponse:
    """Return allowlisted providers/models and masked user key hints (never raw secrets)."""
    allowed = settings.get_allowed_models()
    server_configured = {
        provider: _is_server_provider_configured(provider) for provider in allowed
    }
    rows = db.query(UserLLMKey).filter(UserLLMKey.user_id == current_user.id).all()
    user_keys = {row.provider: row.key_hint for row in rows if row.provider in allowed}
    return ProvidersResponse(
        default_provider=settings.LLM_PROVIDER,
        providers=allowed,
        server_configured=server_configured,
        user_keys=user_keys,
    )


@router.put("/api-keys", response_model=UserApiKeyStatusResponse)
@router.post("/api-keys", response_model=UserApiKeyStatusResponse)
def upsert_user_api_key(
    payload: UserApiKeyUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserApiKeyStatusResponse:
    """Encrypt and store or update the authenticated user's API key for Gemini/OpenAI/Groq."""
    encrypted = encrypt_user_secret(payload.api_key)
    hint = mask_api_key(payload.api_key)

    existing = (
        db.query(UserLLMKey)
        .filter(UserLLMKey.user_id == current_user.id, UserLLMKey.provider == payload.provider)
        .first()
    )
    if existing is None:
        db.add(
            UserLLMKey(
                user_id=current_user.id,
                provider=payload.provider,
                encrypted_api_key=encrypted,
                key_hint=hint,
            )
        )
    else:
        existing.encrypted_api_key = encrypted
        existing.key_hint = hint
    db.commit()

    return UserApiKeyStatusResponse(
        provider=payload.provider,
        configured=True,
        key_hint=hint,
    )


@router.delete("/api-keys/{provider}", response_model=UserApiKeyStatusResponse)
def delete_user_api_key(
    provider: Literal["gemini", "openai", "groq"],
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserApiKeyStatusResponse:
    """Remove the authenticated user's stored API key for the given remote provider."""
    deleted = (
        db.query(UserLLMKey)
        .filter(UserLLMKey.user_id == current_user.id, UserLLMKey.provider == provider)
        .delete()
    )
    if deleted:
        db.commit()

    return UserApiKeyStatusResponse(
        provider=provider,
        configured=False,
        key_hint=None,
    )
