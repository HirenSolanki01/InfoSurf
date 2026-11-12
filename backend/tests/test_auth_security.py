"""Security tests for password hashing, JWT validation, refresh rotation, lockout, and rate limits."""

import hashlib
import os
from datetime import timedelta

import jwt
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import settings
from app.models import RefreshToken, User
from app.security import (
    create_access_token,
    decode_access_token,
    get_password_hash,
    verify_password,
)


def _legacy_pbkdf2_hash(password: str) -> str:
    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
    return f"{salt.hex()}:{key.hex()}"


def test_argon2id_hashing_and_legacy_upgrade_on_login(
    client: TestClient, db_session: Session
) -> None:
    new_hash = get_password_hash("StrongPass!2026")
    assert new_hash.startswith("$argon2id$")
    assert verify_password("StrongPass!2026", new_hash)
    assert not verify_password("WrongPass!2026", new_hash)

    # Seed legacy PBKDF2 user
    legacy_pw = "LegacyUserPass!2026"
    legacy_user = User(
        email="legacy@example.com",
        password_hash=_legacy_pbkdf2_hash(legacy_pw),
    )
    db_session.add(legacy_user)
    db_session.commit()

    res = client.post("/api/auth/login", json={"email": "legacy@example.com", "password": legacy_pw})
    assert res.status_code == 200
    assert res.json()["token_type"] == "bearer"

    db_session.refresh(legacy_user)
    assert legacy_user.password_hash.startswith("$argon2id$")
    assert verify_password(legacy_pw, legacy_user.password_hash)


def test_signup_password_policy_and_no_email_enumeration(client: TestClient) -> None:
    # Weak / short / common / email-matching passwords rejected
    for bad_pw in ["short123", "password123", "alice@example.com"]:
        res = client.post("/api/auth/signup", json={"email": "alice@example.com", "password": bad_pw})
        assert res.status_code == 422

    # Valid signup normalizes email
    res1 = client.post(
        "/api/auth/signup",
        json={"email": "  Alice@Example.COM  ", "password": "VeryStrongPassword!99"},
    )
    assert res1.status_code == 201
    assert res1.json()["email"] == "alice@example.com"

    # Duplicate signup does not reveal "already exists"
    res2 = client.post(
        "/api/auth/signup",
        json={"email": "alice@example.com", "password": "AnotherStrongPassword!99"},
    )
    assert res2.status_code == 400
    assert "already exists" not in res2.json()["detail"].lower()


def test_jwt_claims_and_rejection_of_forged_and_alg_none_tokens() -> None:
    token = create_access_token(subject="alice@example.com", user_id=42)
    payload = decode_access_token(token)
    assert payload is not None
    assert payload["iss"] == settings.JWT_ISSUER
    assert payload["aud"] == settings.JWT_AUDIENCE
    assert "jti" in payload and "iat" in payload and "exp" in payload
    assert payload["exp"] - payload["iat"] == settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60

    # alg=none token rejected
    alg_none = jwt.encode(payload, key="", algorithm=None)  # type: ignore[arg-type]
    assert decode_access_token(alg_none) is None

    # Wrong signature rejected
    forged = jwt.encode(payload, "wrong_secret_key_for_signing_test_123456", algorithm="HS256")
    assert decode_access_token(forged) is None

    # Wrong audience / issuer rejected
    wrong_aud = jwt.encode(
        {**payload, "aud": "other-service"},
        settings.SECRET_KEY.get_secret_value(),
        algorithm="HS256",
    )
    assert decode_access_token(wrong_aud) is None

    wrong_iss = jwt.encode(
        {**payload, "iss": "evil-issuer"},
        settings.SECRET_KEY.get_secret_value(),
        algorithm="HS256",
    )
    assert decode_access_token(wrong_iss) is None

    # Expired token rejected
    expired = create_access_token(
        subject="alice@example.com",
        user_id=42,
        expires_delta=timedelta(minutes=-1),
    )
    assert decode_access_token(expired) is None


def test_account_lockout_after_five_failed_logins(
    client: TestClient, db_session: Session
) -> None:
    pw = "CorrectHorseBatteryStaple!99"
    user = User(email="locktest@example.com", password_hash=get_password_hash(pw))
    db_session.add(user)
    db_session.commit()

    # Use distinct X-Forwarded-For / ignore IP limit? Rate limit is 5/min per IP+email,
    # so 5 failed attempts happen right at the threshold before 429 kicks in on #6.
    for _ in range(5):
        res = client.post(
            "/api/auth/login",
            json={"email": "locktest@example.com", "password": "wrong-password"},
        )
        assert res.status_code == 401

    db_session.refresh(user)
    assert user.failed_login_count == 5
    assert user.locked_until is not None

    # Reset only rate limit window to verify DB lockout itself blocks even the right password
    from app.limiter import limiter

    limiter._storage.reset()
    res_locked = client.post(
        "/api/auth/login",
        json={"email": "locktest@example.com", "password": pw},
    )
    assert res_locked.status_code == 423


def test_refresh_rotation_csrf_reuse_detection_and_logout(
    client: TestClient, db_session: Session
) -> None:
    pw = "RefreshFlowPassword!2026"
    client.post("/api/auth/signup", json={"email": "refresh@example.com", "password": pw})

    login_res = client.post("/api/auth/login", json={"email": "refresh@example.com", "password": pw})
    assert login_res.status_code == 200
    old_cookie = login_res.cookies.get("refresh_token")
    assert old_cookie is not None

    # CSRF check: missing header rejected
    no_csrf = client.post("/api/auth/refresh")
    assert no_csrf.status_code == 403

    # CSRF check: disallowed Origin rejected
    bad_origin = client.post(
        "/api/auth/refresh",
        headers={"X-Requested-With": "XMLHttpRequest", "Origin": "https://evil.example.com"},
    )
    assert bad_origin.status_code == 403

    # Valid refresh rotates cookie
    ref_res = client.post(
        "/api/auth/refresh",
        headers={"X-Requested-With": "XMLHttpRequest", "Origin": "http://localhost:5173"},
    )
    assert ref_res.status_code == 200
    new_cookie = ref_res.cookies.get("refresh_token")
    assert new_cookie is not None and new_cookie != old_cookie

    # Replaying old rotated refresh token triggers reuse detection & revokes active tokens
    client.cookies.clear()
    client.cookies.set("refresh_token", old_cookie)
    replay_res = client.post(
        "/api/auth/refresh",
        headers={"X-Requested-With": "XMLHttpRequest"},
    )
    assert replay_res.status_code == 401

    active_rows = (
        db_session.query(RefreshToken).filter(RefreshToken.revoked_at.is_(None)).count()
    )
    assert active_rows == 0

    # Clear manually injected root-path cookie before re-logging in
    client.cookies.clear()

    # Logout revokes current token
    login_res2 = client.post("/api/auth/login", json={"email": "refresh@example.com", "password": pw})
    assert login_res2.status_code == 200
    logout_res = client.post("/api/auth/logout", headers={"X-Requested-With": "XMLHttpRequest"})
    assert logout_res.status_code == 200
    assert db_session.query(RefreshToken).filter(RefreshToken.revoked_at.is_(None)).count() == 0


def test_change_password_revokes_refresh_tokens(client: TestClient, db_session: Session) -> None:
    old_pw = "OldPassword!2026"
    new_pw = "BrandNewPassword!2026"
    client.post("/api/auth/signup", json={"email": "rotate@example.com", "password": old_pw})
    login_res = client.post("/api/auth/login", json={"email": "rotate@example.com", "password": old_pw})
    access_token = login_res.json()["access_token"]

    res = client.post(
        "/api/auth/change-password",
        headers={"Authorization": f"Bearer {access_token}"},
        json={"current_password": old_pw, "new_password": new_pw},
    )
    assert res.status_code == 200
    assert db_session.query(RefreshToken).filter(RefreshToken.revoked_at.is_(None)).count() == 0

    # Old password fails, new password succeeds
    assert (
        client.post("/api/auth/login", json={"email": "rotate@example.com", "password": old_pw}).status_code
        == 401
    )
    assert (
        client.post("/api/auth/login", json={"email": "rotate@example.com", "password": new_pw}).status_code
        == 200
    )


def test_login_rate_limiting_returns_429_with_retry_after(client: TestClient) -> None:
    for i in range(5):
        res = client.post(
            "/api/auth/login",
            json={"email": "ratelimit@example.com", "password": f"WrongPass!{i}"},
        )
        assert res.status_code == 401

    limited = client.post(
        "/api/auth/login",
        json={"email": "ratelimit@example.com", "password": "WrongPass!99"},
    )
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers
    assert int(limited.headers["Retry-After"]) >= 1


def test_signup_rate_limit_returns_429(client: TestClient) -> None:
    for i in range(5):
        res = client.post(
            "/api/auth/signup",
            json={"email": f"user{i}@example.com", "password": "StrongPassword!2026"},
        )
        assert res.status_code == 201

    limited = client.post(
        "/api/auth/signup",
        json={"email": "user5@example.com", "password": "StrongPassword!2026"},
    )
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers

