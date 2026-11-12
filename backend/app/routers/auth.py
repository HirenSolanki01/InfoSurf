"""Authentication, session management, and password rotation endpoints."""

import logging
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from slowapi.util import get_remote_address
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.limiter import enforce_rate_limit, limiter
from app.models import RefreshToken, User
from app.schemas import (
    ChangePasswordRequest,
    LoginRequest,
    Token,
    UserCreate,
    UserResponse,
)
from app.security import (
    create_access_token,
    decode_access_token,
    generate_refresh_token,
    get_password_hash,
    hash_refresh_token,
    needs_rehash,
    verify_dummy_password,
    verify_password,
)
from app.services.rag_service import VectorStoreUnavailable, delete_user_vectors

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login/form")

REFRESH_COOKIE_NAME = "refresh_token"
REFRESH_COOKIE_PATH = "/api/auth"
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15


def _as_utc(dt: datetime | None) -> datetime | None:
    """Normalize naive SQLite datetimes to UTC for safe comparisons."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _set_refresh_cookie(response: Response, raw_token: str) -> None:
    """Attach the HttpOnly refresh token cookie scoped to /api/auth."""
    is_prod = settings.ENVIRONMENT == "production"
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        secure=is_prod,
        samesite="strict" if is_prod else "lax",
        path=REFRESH_COOKIE_PATH,
        max_age=settings.REFRESH_TOKEN_EXPIRE_DAYS * 86400,
    )


def _clear_refresh_cookie(response: Response) -> None:
    """Delete the refresh token cookie from the client."""
    is_prod = settings.ENVIRONMENT == "production"
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=is_prod,
        samesite="strict" if is_prod else "lax",
    )


def _verify_csrf_for_cookie_endpoint(request: Request) -> None:
    """Require a custom header and validate Origin/Referer for cookie-authenticated endpoints."""
    if request.headers.get("X-Requested-With") != "XMLHttpRequest":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing CSRF protection header.",
        )

    origin = request.headers.get("Origin")
    if origin:
        if origin not in settings.FRONTEND_ORIGINS:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Origin not allowed.",
            )
        return

    referer = request.headers.get("Referer")
    if referer:
        parsed = urlparse(referer)
        referer_origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
        if referer_origin not in settings.FRONTEND_ORIGINS:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Referer origin not allowed.",
            )
        return

    if settings.ENVIRONMENT == "production":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Origin header required.",
        )


def _issue_session_tokens(
    user: User, request: Request, response: Response, db: Session
) -> dict[str, str]:
    """Create a short-lived access token and rotating refresh cookie for a user."""
    now = datetime.now(UTC)
    raw_refresh = generate_refresh_token()
    user_agent = (request.headers.get("User-Agent") or "")[:255] or None
    refresh_row = RefreshToken(
        user_id=user.id,
        token_hash=hash_refresh_token(raw_refresh),
        expires_at=now + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS),
        user_agent=user_agent,
    )
    db.add(refresh_row)
    db.commit()

    _set_refresh_cookie(response, raw_refresh)
    access_token = create_access_token(subject=user.email, user_id=user.id)
    return {"access_token": access_token, "token_type": "bearer"}


def _authenticate_user(email: str, password: str, db: Session) -> User:
    """Verify credentials with constant-time behavior, lockout, and transparent Argon2id upgrade."""
    normalized_email = email.strip().lower()
    now = datetime.now(UTC)
    user = db.query(User).filter(User.email == normalized_email).first()

    if user is None:
        verify_dummy_password(password)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
        )

    if not user.is_active:
        verify_dummy_password(password)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account is inactive.",
        )

    locked_until = _as_utc(user.locked_until)
    if locked_until is not None and locked_until > now:
        verify_dummy_password(password)
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail="Account temporarily locked due to too many failed login attempts.",
        )

    if not verify_password(password, user.password_hash):
        user.failed_login_count = (user.failed_login_count or 0) + 1
        if user.failed_login_count >= MAX_FAILED_LOGINS:
            user.locked_until = now + timedelta(minutes=LOCKOUT_MINUTES)
            logger.warning("Locked user_id=%s after failed login threshold", user.id)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password.",
        )

    user.failed_login_count = 0
    user.locked_until = None
    if needs_rehash(user.password_hash):
        user.password_hash = get_password_hash(password)
        logger.info("Upgraded password hash to Argon2id for user_id=%s", user.id)
    db.commit()
    return user


def get_current_user(
    request: Request,
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Resolve and validate the authenticated active user from the Bearer JWT."""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    payload = decode_access_token(token)
    if payload is None:
        raise credentials_exception

    email = payload.get("sub")
    user_id = payload.get("user_id")
    if not isinstance(email, str) or not isinstance(user_id, int):
        raise credentials_exception

    user = db.query(User).filter(User.id == user_id, User.email == email).first()
    if user is None or not user.is_active:
        raise credentials_exception

    request.state.user_id = user.id
    return user


@router.post("/signup", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("5/hour")
def signup(request: Request, user_in: UserCreate, db: Session = Depends(get_db)) -> User:
    """Register a new user account with timing-normalized duplicate checking."""
    # Hash unconditionally before checking existence so response timing does not leak emails.
    password_hash = get_password_hash(user_in.password)
    existing_user = db.query(User).filter(User.email == user_in.email).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unable to complete registration with the provided details.",
        )

    new_user = User(email=user_in.email, password_hash=password_hash)
    db.add(new_user)
    db.commit()
    db.refresh(new_user)
    return new_user


@router.post("/login", response_model=Token)
def login(
    request: Request,
    response: Response,
    login_in: LoginRequest,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Authenticate via JSON credentials and issue access token + refresh cookie."""
    client_ip = get_remote_address(request)
    enforce_rate_limit(f"login:{client_ip}:{login_in.email}", "5/minute")

    user = _authenticate_user(login_in.email, login_in.password, db)
    return _issue_session_tokens(user, request, response, db)


if settings.ENVIRONMENT == "development":

    @router.post("/login/form", response_model=Token)
    def login_form(
        request: Request,
        response: Response,
        form_data: OAuth2PasswordRequestForm = Depends(),
        db: Session = Depends(get_db),
    ) -> dict[str, str]:
        """OAuth2 form login endpoint exposed only in development for Swagger UI."""
        normalized_email = form_data.username.strip().lower()
        client_ip = get_remote_address(request)
        enforce_rate_limit(f"login:{client_ip}:{normalized_email}", "5/minute")

        user = _authenticate_user(normalized_email, form_data.password, db)
        return _issue_session_tokens(user, request, response, db)


@router.post("/refresh", response_model=Token)
@limiter.limit("30/minute")
def refresh_session(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Rotate the HttpOnly refresh cookie and issue a fresh 15-minute access token."""
    _verify_csrf_for_cookie_endpoint(request)

    raw_token = request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw_token:
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token missing.",
        )

    token_hash = hash_refresh_token(raw_token)
    token_row = db.query(RefreshToken).filter(RefreshToken.token_hash == token_hash).first()
    if token_row is None:
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid refresh token.",
        )

    now = datetime.now(UTC)
    if token_row.revoked_at is not None:
        # Token reuse detected: revoke all active sessions for this user.
        (
            db.query(RefreshToken)
            .filter(
                RefreshToken.user_id == token_row.user_id,
                RefreshToken.revoked_at.is_(None),
            )
            .update({"revoked_at": now}, synchronize_session=False)
        )
        db.commit()
        _clear_refresh_cookie(response)
        logger.warning("Refresh token reuse detected for user_id=%s", token_row.user_id)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked.",
        )

    expires_at = _as_utc(token_row.expires_at)
    if expires_at is None or expires_at <= now:
        token_row.revoked_at = now
        db.commit()
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token expired.",
        )

    user = db.query(User).filter(User.id == token_row.user_id).first()
    if user is None or not user.is_active:
        token_row.revoked_at = now
        db.commit()
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account unavailable.",
        )

    locked_until = _as_utc(user.locked_until)
    if locked_until is not None and locked_until > now:
        _clear_refresh_cookie(response)
        raise HTTPException(
            status_code=status.HTTP_423_LOCKED,
            detail="Account temporarily locked.",
        )

    token_row.revoked_at = now
    db.flush()
    return _issue_session_tokens(user, request, response, db)


@router.post("/logout")
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Revoke the active refresh token cookie and clear it from the client."""
    _verify_csrf_for_cookie_endpoint(request)

    raw_token = request.cookies.get(REFRESH_COOKIE_NAME)
    if raw_token:
        token_hash = hash_refresh_token(raw_token)
        token_row = db.query(RefreshToken).filter(RefreshToken.token_hash == token_hash).first()
        if token_row and token_row.revoked_at is None:
            token_row.revoked_at = datetime.now(UTC)
            db.commit()

    _clear_refresh_cookie(response)
    return {"detail": "Logged out successfully."}


@router.post("/change-password")
def change_password(
    response: Response,
    req: ChangePasswordRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Verify current password, store new Argon2id hash, and revoke all refresh tokens."""
    if not verify_password(req.current_password, current_user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Current password is incorrect.",
        )

    if req.new_password.strip().lower() == current_user.email.strip().lower():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must not be identical to your email address.",
        )

    now = datetime.now(UTC)
    current_user.password_hash = get_password_hash(req.new_password)
    (
        db.query(RefreshToken)
        .filter(
            RefreshToken.user_id == current_user.id,
            RefreshToken.revoked_at.is_(None),
        )
        .update({"revoked_at": now}, synchronize_session=False)
    )
    db.commit()
    _clear_refresh_cookie(response)
    return {"detail": "Password changed successfully."}


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)) -> User:
    """Return the authenticated user's profile."""
    return current_user


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_me(
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    """Permanently delete the user account, SQL data, sessions, and all vector embeddings."""
    try:
        delete_user_vectors(user_id=current_user.id)
    except VectorStoreUnavailable as exc:
        logger.warning(
            "Account deletion aborted because vector store is unavailable user_id=%s",
            current_user.id,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Vector store is temporarily unavailable. Please try again later.",
        ) from exc

    db.delete(current_user)
    db.commit()
    _clear_refresh_cookie(response)
