"""Pydantic request and response schemas with strict input validation."""

import re
from datetime import datetime
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    field_validator,
    model_validator,
)

_COMMON_PASSWORDS = frozenset(
    {
        "password",
        "password123",
        "password1234",
        "1234567890",
        "123456789012",
        "qwerty12345",
        "qwertyuiop",
        "admin12345",
        "letmein123",
        "welcome123",
        "infosurf123",
        "changeme123",
        "iloveyou123",
        "0000000000",
        "1111111111",
        "abcdefghij",
    }
)

_CONTROL_CHARS_ALL_RE = re.compile(r"[\x00-\x1f\x7f]")
_CONTROL_CHARS_TEXT_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _normalize_email(value: str) -> str:
    """Normalize an email address by stripping whitespace and lowercasing."""
    if not isinstance(value, str):
        raise TypeError("Email must be a string.")
    return value.strip().lower()


def _validate_strong_password(password: str, email: str | None = None) -> str:
    """Enforce length, common-password, and email-equality rules on new passwords."""
    if len(password) < 10:
        raise ValueError("Password must be at least 10 characters long.")
    if len(password) > 128:
        raise ValueError("Password must be at most 128 characters long.")
    if password.strip().lower() in _COMMON_PASSWORDS:
        raise ValueError("Password is too common. Please choose a stronger password.")
    if email and password.strip().lower() == email.strip().lower():
        raise ValueError("Password must not be identical to your email address.")
    return password


def _clean_name(value: str) -> str:
    """Strip ASCII control characters and surrounding whitespace from names."""
    cleaned = _CONTROL_CHARS_ALL_RE.sub("", value).strip()
    if not cleaned:
        raise ValueError("Name must not be empty.")
    return cleaned


# --- Authentication Schemas ---
class UserCreate(BaseModel):
    """Signup payload with normalized email and password policy enforcement."""

    email: EmailStr
    password: str = Field(..., min_length=10, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return _normalize_email(value)

    @model_validator(mode="after")
    def validate_password_policy(self) -> "UserCreate":
        _validate_strong_password(self.password, email=str(self.email))
        return self


class LoginRequest(BaseModel):
    """Login payload separate from signup validation."""

    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return _normalize_email(value)


class ChangePasswordRequest(BaseModel):
    """Authenticated password change request."""

    current_password: str = Field(..., min_length=1, max_length=128)
    new_password: str = Field(..., min_length=10, max_length=128)

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, value: str) -> str:
        return _validate_strong_password(value)


class UserResponse(BaseModel):
    """Public user profile returned to authenticated clients."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    email: EmailStr
    is_active: bool
    created_at: datetime


class Token(BaseModel):
    """Access token response payload."""

    access_token: str
    token_type: str


class TokenData(BaseModel):
    """Decoded token identity data."""

    email: str | None = None
    user_id: int | None = None


# --- Workspace Schemas ---
class WorkspaceCreate(BaseModel):
    """Workspace creation payload."""

    name: str = Field(..., min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def sanitize_name(cls, value: str) -> str:
        cleaned = _clean_name(value)
        if len(cleaned) > 100:
            raise ValueError("Workspace name must be at most 100 characters.")
        return cleaned


class WorkspaceResponse(BaseModel):
    """Workspace metadata returned by API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    user_id: int
    created_at: datetime


# --- Document Schemas ---
class LinkImportRequest(BaseModel):
    """Request payload for importing a website, GitHub repo, or YouTube video."""

    source_type: Literal["website", "github", "youtube"]
    url: str = Field(..., min_length=1, max_length=2048)

    @field_validator("source_type", mode="before")
    @classmethod
    def normalize_source_type(cls, value: str) -> str:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("url")
    @classmethod
    def clean_url(cls, value: str) -> str:
        cleaned = _CONTROL_CHARS_ALL_RE.sub("", value).strip()
        if not cleaned:
            raise ValueError("URL must not be empty.")
        return cleaned


class DocumentResponse(BaseModel):
    """Document metadata without full extracted text content."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    source_type: str
    source_url: str | None = None
    status: str
    error_code: str | None = None
    workspace_id: int
    created_at: datetime


class DocumentContentResponse(BaseModel):
    """Paginated/truncated document text response for owner-only inspection."""

    id: int
    name: str
    content: str
    total_chars: int
    offset: int
    limit: int
    truncated: bool


# --- Chat Message Schemas ---
class ChatMessageBase(BaseModel):
    """Base chat message representation."""

    role: str
    content: str
    citations: str | None = None


class ChatMessageResponse(ChatMessageBase):
    """Persisted chat message response."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    workspace_id: int
    created_at: datetime


class ChatQuery(BaseModel):
    """Chat query payload using only server-allowlisted provider/model identifiers."""

    model_config = ConfigDict(extra="forbid")

    message: str = Field(..., min_length=1, max_length=4000)
    provider: Literal["local", "ollama", "gemini", "openai", "groq"] | None = None
    model: str | None = Field(default=None, max_length=100)

    @field_validator("message")
    @classmethod
    def sanitize_message(cls, value: str) -> str:
        cleaned = _CONTROL_CHARS_TEXT_RE.sub("", value).strip()
        if not cleaned:
            raise ValueError("Message must not be empty.")
        return cleaned

    @field_validator("model")
    @classmethod
    def sanitize_model(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = _CONTROL_CHARS_ALL_RE.sub("", value).strip()
        return cleaned or None


class ProvidersResponse(BaseModel):
    """Server-allowlisted LLM providers and models (no secrets)."""

    default_provider: str
    providers: dict[str, list[str]]
    server_configured: dict[str, bool] = Field(default_factory=dict)
    user_keys: dict[str, str] = Field(default_factory=dict)


class UserApiKeyUpdate(BaseModel):
    """Validated request body for storing a per-user encrypted remote LLM API key."""

    model_config = ConfigDict(extra="forbid")

    provider: Literal["gemini", "openai", "groq"]
    api_key: str = Field(..., min_length=10, max_length=512)

    @field_validator("api_key")
    @classmethod
    def sanitize_api_key(cls, value: str) -> str:
        cleaned = _CONTROL_CHARS_ALL_RE.sub("", value).strip()
        if len(cleaned) < 10:
            raise ValueError("API key must be at least 10 characters.")
        if any(ch.isspace() for ch in cleaned):
            raise ValueError("API key must not contain whitespace.")
        return cleaned


class UserApiKeyStatusResponse(BaseModel):
    """Safe confirmation after storing or deleting a per-user LLM API key."""

    provider: Literal["gemini", "openai", "groq"]
    configured: bool
    key_hint: str | None = None
