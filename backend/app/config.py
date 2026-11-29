"""Application configuration validated at startup via pydantic-settings."""

import re
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATABASE_URL = f"sqlite:///{(BACKEND_DIR / 'database.db').as_posix()}"
DEFAULT_QDRANT_PATH = str(BACKEND_DIR / "vector_store")

_OLD_DEFAULT_SECRET = "infosurf_super_secret_key_development_only_123456789"
_FORBIDDEN_SECRET_SUBSTRINGS = ("change", "secret_key", "example")

ALLOWED_LLM_MODELS: dict[str, list[str]] = {
    "local": ["local"],
    "ollama": ["llama3.1", "llama3.2", "mistral", "qwen2.5"],
    "gemini": ["gemini-1.5-flash", "gemini-2.0-flash", "gemini-2.5-flash"],
    "openai": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
    "groq": [
        "llama-3.3-70b-versatile",
        "llama-3.1-8b-instant",
        "mixtral-8x7b-32768",
        "gemma2-9b-it",
    ],
}


def _strip_inline_comment(value: str) -> str:
    """Strip whitespace and unquoted .env inline comments (e.g. `# ...` or `val # ...`)."""
    cleaned = value.strip()
    if not cleaned or cleaned.startswith("#"):
        return ""
    return re.split(r"\s+#", cleaned, maxsplit=1)[0].strip()


def _parse_csv_list(value: Any) -> list[str]:
    """Parse a comma-separated string or sequence into a stripped list of strings."""
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    raise ValueError("Expected a comma-separated string or list of strings.")


class Settings(BaseSettings):
    """Validated runtime settings loaded from environment variables and .env."""

    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=True,
    )

    PROJECT_NAME: str = "InfoSurf"
    ENVIRONMENT: Literal["development", "production"] = "development"

    # Security & JWT
    SECRET_KEY: SecretStr
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 15
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    JWT_ISSUER: str = "infosurf"
    JWT_AUDIENCE: str = "infosurf-api"

    # CORS & Host Protection
    FRONTEND_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:5174",
            "http://127.0.0.1:5174",
            "http://localhost:5175",
            "http://127.0.0.1:5175",
            "http://localhost:3000",
            "http://localhost:8080",
        ]
    )
    ALLOWED_HOSTS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1", "testserver"]
    )

    # Databases & Vector Store
    DATABASE_URL: str = DEFAULT_DATABASE_URL
    DB_POOL_SIZE: int = Field(default=10, ge=1, le=100)
    DB_MAX_OVERFLOW: int = Field(default=20, ge=0, le=200)
    DB_POOL_RECYCLE_SECONDS: int = Field(default=1800, ge=60, le=86400)
    QDRANT_URL: str | None = None
    QDRANT_API_KEY: SecretStr | None = None
    QDRANT_COLLECTION: str = "infosurf_chunks"
    QDRANT_PATH: str = DEFAULT_QDRANT_PATH
    QDRANT_TIMEOUT_SECONDS: int = Field(default=30, ge=1, le=300)
    QDRANT_SCORE_THRESHOLD: float = Field(default=0.30, ge=0.0, le=1.0)
    EMBEDDING_MODEL: str = "all-MiniLM-L6-v2"
    PROCESSING_TIMEOUT_MINUTES: int = Field(default=15, ge=1, le=1440)

    # Ingestion & Resource Limits
    MAX_UPLOAD_MB: int = 15
    MAX_PDF_PAGES: int = 300
    PDF_PARSE_TIMEOUT_SECONDS: int = Field(default=30, ge=1, le=300)
    MAX_WEB_BYTES: int = 5_000_000
    MAX_GITHUB_ZIP_MB: int = 50
    MAX_GITHUB_FILES: int = 60
    MAX_CHUNKS_PER_DOC: int = 2000
    MAX_DOCS_PER_WORKSPACE: int = Field(default=200, ge=1, le=10000)
    MAX_DOCS_PER_USER: int = Field(default=1000, ge=1, le=50000)
    HTTP_CONNECT_TIMEOUT_SECONDS: int = Field(default=5, ge=1, le=60)
    HTTP_READ_TIMEOUT_SECONDS: int = Field(default=20, ge=1, le=120)
    GITHUB_TOKEN: SecretStr | None = None

    # LLM & RAG Options (server-side only)
    LLM_PROVIDER: Literal["local", "ollama", "gemini", "openai", "groq"] = "local"
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "llama3.1"
    OLLAMA_TIMEOUT_SECONDS: int = Field(default=120, ge=5, le=600)
    LLM_TIMEOUT_SECONDS: int = Field(default=60, ge=5, le=300)
    ALLOWED_OLLAMA_HOSTS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1", "ollama"]
    )
    GEMINI_API_KEY: SecretStr | None = None
    GEMINI_MODEL: str = "gemini-2.0-flash"
    OPENAI_API_KEY: SecretStr | None = None
    OPENAI_MODEL: str = "gpt-4o-mini"
    GROQ_API_KEY: SecretStr | None = None
    GROQ_MODEL: str = "llama-3.3-70b-versatile"
    MAX_CONTEXT_CHARS: int = Field(default=12000, ge=1000, le=100000)
    RAG_TOP_K: int = Field(default=5, ge=1, le=20)
    CHAT_HISTORY_TURNS: int = Field(default=6, ge=0, le=20)
    ENABLE_RERANKER: bool = False
    RERANKER_MODEL: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"

    @field_validator("SECRET_KEY")
    @classmethod
    def validate_secret_key(cls, value: SecretStr) -> SecretStr:
        """Ensure SECRET_KEY is strong and not a known placeholder or legacy default."""
        raw = value.get_secret_value().strip()
        if len(raw) < 32:
            raise ValueError("SECRET_KEY must be at least 32 characters long.")
        if raw == _OLD_DEFAULT_SECRET:
            raise ValueError("SECRET_KEY must not use the legacy default value.")
        lowered = raw.lower()
        for forbidden in _FORBIDDEN_SECRET_SUBSTRINGS:
            if forbidden in lowered:
                raise ValueError(
                    f"SECRET_KEY must not contain placeholder text '{forbidden}'."
                )
        return SecretStr(raw)

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def normalize_sqlite_url(cls, value: Any) -> str:
        """Resolve relative SQLite paths to BACKEND_DIR so working directory does not change database."""
        raw = str(value or DEFAULT_DATABASE_URL).strip()
        if raw.startswith("sqlite:///./") or raw.startswith("sqlite://./"):
            rel_name = raw.split("./", 1)[1]
            return f"sqlite:///{BACKEND_DIR / rel_name}"
        return raw

    @field_validator("FRONTEND_ORIGINS", "ALLOWED_HOSTS", "ALLOWED_OLLAMA_HOSTS", mode="before")
    @classmethod
    def parse_string_lists(cls, value: Any) -> list[str]:
        """Accept comma-separated strings or lists for origin and host allowlists."""
        return _parse_csv_list(value)

    @field_validator("QDRANT_URL", mode="before")
    @classmethod
    def normalize_optional_url(cls, value: Any) -> str | None:
        """Treat blank or comment-only .env values as None and validate URL structure."""
        if value is None:
            return None
        cleaned = _strip_inline_comment(str(value))
        if not cleaned:
            return None
        parsed = urlsplit(cleaned)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("QDRANT_URL must be a valid http:// or https:// URL.")
        if parsed.hostname.lower().startswith("xxxx"):
            raise ValueError("QDRANT_URL must not use an example placeholder hostname.")
        return cleaned

    @field_validator(
        "QDRANT_API_KEY",
        "GITHUB_TOKEN",
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
        "GROQ_API_KEY",
        mode="before",
    )
    @classmethod
    def normalize_optional_secrets(cls, value: Any) -> Any:
        """Treat blank or inline-comment-only optional SecretStr fields as None."""
        if value is None or isinstance(value, SecretStr):
            return value
        cleaned = _strip_inline_comment(str(value))
        return cleaned or None

    @model_validator(mode="after")
    def validate_production_constraints(self) -> "Settings":
        """Enforce stricter security invariants in production."""
        if not self.FRONTEND_ORIGINS:
            raise ValueError("FRONTEND_ORIGINS must contain at least one origin.")
        if (
            self.ENVIRONMENT == "production"
            and any("*" in origin for origin in self.FRONTEND_ORIGINS)
        ):
            raise ValueError("Wildcard FRONTEND_ORIGINS is not allowed in production.")
        if self.ENVIRONMENT == "production":
            if not self.QDRANT_URL:
                raise ValueError("QDRANT_URL is required in production.")
            if not self.QDRANT_URL.startswith("https://"):
                raise ValueError("QDRANT_URL must use https:// in production.")
            if self.QDRANT_API_KEY is None or not self.QDRANT_API_KEY.get_secret_value().strip():
                raise ValueError("QDRANT_API_KEY is required in production.")
            if not self.ALLOWED_HOSTS or any("*" in h for h in self.ALLOWED_HOSTS):
                raise ValueError("ALLOWED_HOSTS must be explicit (no wildcards) in production.")
            ollama_parsed = urlsplit(self.OLLAMA_BASE_URL.strip())
            ollama_host = (ollama_parsed.hostname or "").lower()
            allowed_ollama = {h.lower() for h in self.ALLOWED_OLLAMA_HOSTS}
            if (
                ollama_parsed.scheme not in ("http", "https")
                or not ollama_host
                or "*" in allowed_ollama
                or ollama_host not in allowed_ollama
            ):
                raise ValueError("OLLAMA_BASE_URL host must be in ALLOWED_OLLAMA_HOSTS in production.")
        return self

    def get_allowed_models(self) -> dict[str, list[str]]:
        """Return server-allowlisted models per provider, including configured defaults."""
        models = {k: list(v) for k, v in ALLOWED_LLM_MODELS.items()}
        for provider_name, configured_model in (
            ("ollama", self.OLLAMA_MODEL),
            ("gemini", self.GEMINI_MODEL),
            ("openai", self.OPENAI_MODEL),
            ("groq", self.GROQ_MODEL),
        ):
            cleaned = (configured_model or "").strip()
            if cleaned and cleaned not in models[provider_name]:
                models[provider_name].insert(0, cleaned)
        return models


settings = Settings()  # type: ignore[call-arg]
