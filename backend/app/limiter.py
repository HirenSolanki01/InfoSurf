"""Rate limiting configuration and helpers built on slowapi and limits."""

import time

from fastapi import HTTPException, Request, status
from fastapi.responses import JSONResponse
from limits import parse as parse_limit
from slowapi import Limiter
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

limiter = Limiter(key_func=get_remote_address, headers_enabled=False)


def get_user_rate_limit_key(request: Request) -> str:
    """Key rate limits by authenticated user_id when available, otherwise client IP."""
    user_id = getattr(request.state, "user_id", None)
    if user_id is not None:
        return f"user:{user_id}"
    return f"ip:{get_remote_address(request)}"


def _compute_retry_after(limit_item: object, keys: list[str]) -> str:
    """Calculate integer seconds until the current rate-limit window resets."""
    try:
        window_stats = limiter._limiter.get_window_stats(limit_item, *keys)  # type: ignore[arg-type]
        return str(max(1, int(window_stats[0] - time.time()) + 1))
    except (AttributeError, TypeError, ValueError):
        return "60"


def enforce_rate_limit(key: str, limit_spec: str) -> None:
    """Programmatically enforce a rate limit for composite keys such as IP+email."""
    if not limiter.enabled:
        return
    limit_item = parse_limit(limit_spec)
    if not limiter._limiter.hit(limit_item, key):
        retry_after = _compute_retry_after(limit_item, [key])
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
            headers={"Retry-After": retry_after},
        )


def rate_limit_exceeded_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    """Return a standardized 429 JSON response with Retry-After header."""
    retry_after = "60"
    view_limit = getattr(request.state, "view_rate_limit", None)
    if view_limit is not None and len(view_limit) == 2:
        retry_after = _compute_retry_after(view_limit[0], view_limit[1])

    return JSONResponse(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        content={"detail": "Too many requests. Please try again later."},
        headers={"Retry-After": retry_after},
    )
