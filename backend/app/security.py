"""Cryptographic helpers for Argon2id password hashing, JWT tokens, and refresh tokens."""

import contextlib
import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.config import settings

_password_hasher = PasswordHasher()
# Precomputed dummy hash used when an account does not exist to equalize login timing.
_DUMMY_ARGON2_HASH = _password_hasher.hash("infosurf-dummy-password-for-timing-normalization")


def _verify_legacy_pbkdf2(plain_password: str, hashed_password: str) -> bool:
    """Verify legacy salt_hex:hash_hex PBKDF2-SHA256 (100k iterations) in constant time."""
    try:
        salt_hex, hash_hex = hashed_password.split(":", maxsplit=1)
        salt = bytes.fromhex(salt_hex)
        stored_hash = bytes.fromhex(hash_hex)
    except ValueError:
        return False

    if not salt or not stored_hash:
        return False

    computed = hashlib.pbkdf2_hmac(
        "sha256",
        plain_password.encode("utf-8"),
        salt,
        100_000,
    )
    return hmac.compare_digest(computed, stored_hash)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against an Argon2id or legacy PBKDF2-SHA256 hash."""
    if not plain_password or not hashed_password:
        return False

    if hashed_password.startswith("$argon2"):
        try:
            return _password_hasher.verify(hashed_password, plain_password)
        except (VerifyMismatchError, InvalidHashError, VerificationError):
            return False

    if ":" in hashed_password:
        return _verify_legacy_pbkdf2(plain_password, hashed_password)

    return False


def verify_dummy_password(plain_password: str = "dummy-check") -> None:
    """Run an Argon2id verification against a dummy hash to normalize non-existent user timing."""
    with contextlib.suppress(VerifyMismatchError, InvalidHashError, VerificationError):
        _password_hasher.verify(_DUMMY_ARGON2_HASH, plain_password)


def needs_rehash(hashed_password: str) -> bool:
    """Return True if the stored hash is legacy PBKDF2 or uses outdated Argon2id parameters."""
    if not hashed_password.startswith("$argon2"):
        return True
    try:
        return _password_hasher.check_needs_rehash(hashed_password)
    except InvalidHashError:
        return True


def get_password_hash(password: str) -> str:
    """Hash a password with Argon2id."""
    return _password_hasher.hash(password)


def create_access_token(
    subject: str | Any,
    user_id: int,
    expires_delta: timedelta | None = None,
) -> str:
    """Create a signed HS256 JWT access token with standard security claims."""
    now = datetime.now(UTC)
    expire = now + (
        expires_delta
        if expires_delta is not None
        else timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )

    payload: dict[str, Any] = {
        "iat": now,
        "exp": expire,
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "jti": str(uuid.uuid4()),
        "sub": str(subject),
        "user_id": user_id,
        "type": "access",
    }
    return jwt.encode(
        payload,
        settings.SECRET_KEY.get_secret_value(),
        algorithm="HS256",
    )


def decode_access_token(token: str) -> dict[str, Any] | None:
    """Validate and decode an access JWT; return None on any validation failure."""
    try:
        decoded = jwt.decode(
            token,
            settings.SECRET_KEY.get_secret_value(),
            algorithms=["HS256"],
            issuer=settings.JWT_ISSUER,
            audience=settings.JWT_AUDIENCE,
            options={"require": ["exp", "sub", "iss", "aud", "iat", "jti"]},
        )
    except jwt.PyJWTError:
        return None

    if decoded.get("type") != "access":
        return None
    if not isinstance(decoded.get("user_id"), int):
        return None
    return decoded


def generate_refresh_token() -> str:
    """Generate a high-entropy opaque refresh token."""
    return secrets.token_urlsafe(48)


def hash_refresh_token(raw_token: str) -> str:
    """Compute a SHA-256 hex digest of a refresh token for database storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
