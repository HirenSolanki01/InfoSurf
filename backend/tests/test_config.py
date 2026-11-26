"""Configuration validation tests for startup fail-fast behavior."""

import pytest
from pydantic import ValidationError

from app.config import Settings

STRONG_KEY = "a_very_strong_random_signing_key_with_over_32_characters_12345"


def test_missing_secret_key_refuses_to_start(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    "bad_secret",
    [
        "too_short_secret",
        "infosurf_super_secret_key_development_only_123456789",
        "please_change_me_to_something_long_enough_123456",
        "this_is_a_secret_key_value_that_should_be_rejected_123",
        "example_value_for_development_testing_only_12345678",
    ],
)
def test_weak_or_placeholder_secret_key_rejected(bad_secret: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, SECRET_KEY=bad_secret)  # type: ignore[call-arg, arg-type]


def test_secret_str_not_exposed_in_repr() -> None:
    cfg = Settings(  # type: ignore[call-arg]
        _env_file=None,
        SECRET_KEY=STRONG_KEY,  # type: ignore[arg-type]
        GEMINI_API_KEY="AIza_fake_test_secret_should_not_leak",  # type: ignore[arg-type]
    )
    rendered = repr(cfg) + str(cfg)
    assert STRONG_KEY not in rendered
    assert "AIza_fake_test_secret_should_not_leak" not in rendered


def test_production_requires_https_qdrant_and_explicit_cors() -> None:
    with pytest.raises(ValidationError):
        Settings(  # type: ignore[call-arg]
            _env_file=None,
            ENVIRONMENT="production",
            SECRET_KEY=STRONG_KEY,  # type: ignore[arg-type]
        )

    with pytest.raises(ValidationError):
        Settings(  # type: ignore[call-arg]
            _env_file=None,
            ENVIRONMENT="production",
            SECRET_KEY=STRONG_KEY,  # type: ignore[arg-type]
            QDRANT_URL="http://insecure.qdrant.example:6333",
            QDRANT_API_KEY="qdrant-key-123",  # type: ignore[arg-type]
            FRONTEND_ORIGINS="https://app.example.com",  # type: ignore[arg-type]
        )

    with pytest.raises(ValidationError):
        Settings(  # type: ignore[call-arg]
            _env_file=None,
            ENVIRONMENT="production",
            SECRET_KEY=STRONG_KEY,  # type: ignore[arg-type]
            QDRANT_URL="https://cluster.cloud.qdrant.io:6333",
            QDRANT_API_KEY="qdrant-key-123",  # type: ignore[arg-type]
            FRONTEND_ORIGINS="*",  # type: ignore[arg-type]
        )

    cfg = Settings(  # type: ignore[call-arg]
        _env_file=None,
        ENVIRONMENT="production",
        SECRET_KEY=STRONG_KEY,  # type: ignore[arg-type]
        QDRANT_URL="https://cluster.cloud.qdrant.io:6333",
        QDRANT_API_KEY="qdrant-key-123",  # type: ignore[arg-type]
        FRONTEND_ORIGINS="https://app.example.com,https://admin.example.com",  # type: ignore[arg-type]
        ALLOWED_HOSTS="api.example.com",  # type: ignore[arg-type]
    )
    assert cfg.FRONTEND_ORIGINS == ["https://app.example.com", "https://admin.example.com"]
    assert cfg.ALLOWED_HOSTS == ["api.example.com"]


def test_inline_comment_qdrant_url_and_optional_keys_normalize_to_none() -> None:
    cfg = Settings(  # type: ignore[call-arg]
        _env_file=None,
        ENVIRONMENT="development",
        SECRET_KEY=STRONG_KEY,  # type: ignore[arg-type]
        QDRANT_URL="  # e.g. https://xxxx.region.cloud.qdrant.io:6333",
        QDRANT_API_KEY="  # optional",  # type: ignore[arg-type]
        GEMINI_API_KEY="",  # type: ignore[arg-type]
    )
    assert cfg.QDRANT_URL is None
    assert cfg.QDRANT_API_KEY is None
    assert cfg.GEMINI_API_KEY is None

    with pytest.raises(ValidationError):
        Settings(  # type: ignore[call-arg]
            _env_file=None,
            ENVIRONMENT="development",
            SECRET_KEY=STRONG_KEY,  # type: ignore[arg-type]
            QDRANT_URL="https://xxxx.region.cloud.qdrant.io:6333",
        )

    with pytest.raises(ValidationError):
        Settings(  # type: ignore[call-arg]
            _env_file=None,
            ENVIRONMENT="development",
            SECRET_KEY=STRONG_KEY,  # type: ignore[arg-type]
            QDRANT_URL="not-a-valid-url",
        )
