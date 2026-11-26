"""Cryptographic helpers for Argon2id password hashing, JWT tokens, and refresh tokens."""

import base64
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


def _derive_secret_subkeys() -> tuple[bytes, bytes]:
    """Derive domain-separated encryption and MAC subkeys from SECRET_KEY."""
    master = settings.SECRET_KEY.get_secret_value().encode("utf-8")
    enc_key = hmac.new(master, b"infosurf-llm-key-enc-v1", hashlib.sha256).digest()
    mac_key = hmac.new(master, b"infosurf-llm-key-mac-v1", hashlib.sha256).digest()
    return enc_key, mac_key


def _sha256_ctr_xor(enc_key: bytes, iv: bytes, data: bytes) -> bytes:
    """Apply a SHA-256 CTR keystream XOR transform to plaintext or ciphertext bytes."""
    out = bytearray(len(data))
    offset = 0
    counter = 0
    while offset < len(data):
        block = hashlib.sha256(enc_key + iv + counter.to_bytes(4, "big")).digest()
        chunk_len = min(len(block), len(data) - offset)
        for idx in range(chunk_len):
            out[offset + idx] = data[offset + idx] ^ block[idx]
        offset += chunk_len
        counter += 1
    return bytes(out)


def encrypt_user_secret(plaintext: str) -> str:
    """Encrypt a user-supplied secret using authenticated Encrypt-then-MAC."""
    cleaned = plaintext.strip()
    if not cleaned:
        raise ValueError("Cannot encrypt an empty secret")
    enc_key, mac_key = _derive_secret_subkeys()
    iv = secrets.token_bytes(16)
    ciphertext = _sha256_ctr_xor(enc_key, iv, cleaned.encode("utf-8"))
    mac = hmac.new(mac_key, b"\x01" + iv + ciphertext, hashlib.sha256).digest()
    payload = base64.urlsafe_b64encode(iv + mac + ciphertext).decode("ascii")
    return f"v1:{payload}"


def decrypt_user_secret(token: str) -> str:
    """Authenticate and decrypt a secret created by encrypt_user_secret."""
    if not token or not token.startswith("v1:"):
        raise ValueError("Unsupported encrypted secret format")
    try:
        raw = base64.urlsafe_b64decode(token[3:].encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise ValueError("Malformed encrypted secret payload") from exc

    if len(raw) < 16 + 32 + 1:
        raise ValueError("Truncated encrypted secret payload")

    iv = raw[:16]
    mac = raw[16:48]
    ciphertext = raw[48:]
    enc_key, mac_key = _derive_secret_subkeys()
    expected_mac = hmac.new(mac_key, b"\x01" + iv + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(mac, expected_mac):
        raise ValueError("Encrypted secret integrity check failed")

    plaintext_bytes = _sha256_ctr_xor(enc_key, iv, ciphertext)
    try:
        return plaintext_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Corrupted encrypted secret plaintext") from exc


def mask_api_key(plaintext: str) -> str:
    """Return a non-sensitive masked display hint ending with at most 4 characters."""
    cleaned = plaintext.strip()
    if len(cleaned) <= 4:
        return "••••"
    return f"••••{cleaned[-4:]}"
