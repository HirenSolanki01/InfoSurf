"""FastAPI application entrypoint with HTTP, rate-limit, and logging hardening."""

import asyncio
import contextvars
import logging
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from slowapi.errors import RateLimitExceeded
from sqlalchemy import text
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import settings
from app.database import SessionLocal
from app.limiter import limiter, rate_limit_exceeded_handler
from app.routers import auth, chat, workspaces
from app.routers import settings as settings_router
from app.services import rag_service

request_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class RequestIDLogFilter(logging.Filter):
    """Inject the active request_id context variable into every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_ctx.get()
        return True


def _configure_logging() -> None:
    """Configure application logging with request ID correlation."""
    root_logger = logging.getLogger()
    if not root_logger.handlers:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s %(levelname)s [req=%(request_id)s] %(name)s: %(message)s",
        )
    req_filter = RequestIDLogFilter()
    for handler in root_logger.handlers:
        if not any(isinstance(f, RequestIDLogFilter) for f in handler.filters):
            handler.addFilter(req_filter)


logger = logging.getLogger(__name__)


class _BodyTooLargeError(Exception):
    """Internal sentinel raised when a streamed request body exceeds the configured limit."""


class BodySizeLimitMiddleware:
    """Pure ASGI middleware enforcing Content-Length and streamed body size limits."""

    def __init__(self, app: ASGIApp, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        content_length = headers.get("content-length")
        if content_length is not None:
            try:
                if int(content_length) > self.max_body_bytes:
                    resp = JSONResponse(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        content={"detail": "Request body too large."},
                    )
                    await resp(scope, receive, send)
                    return
            except ValueError:
                resp = JSONResponse(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    content={"detail": "Invalid Content-Length header."},
                )
                await resp(scope, receive, send)
                return

        bytes_seen = 0

        async def limited_receive() -> Message:
            nonlocal bytes_seen
            message = await receive()
            if message.get("type") == "http.request":
                bytes_seen += len(message.get("body", b""))
                if bytes_seen > self.max_body_bytes:
                    raise _BodyTooLargeError()
            return message

        try:
            await self.app(scope, limited_receive, send)
        except _BodyTooLargeError:
            resp = JSONResponse(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                content={"detail": "Request body too large."},
            )
            await resp(scope, receive, send)


class SecurityHeadersMiddleware:
    """Pure ASGI middleware attaching strict HTTP security headers to all responses."""

    def __init__(self, app: ASGIApp, is_production: bool) -> None:
        self.app = app
        self.is_production = is_production

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw_headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                extra: list[tuple[bytes, bytes]] = [
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"permissions-policy", b"geolocation=(), microphone=(), camera=()"),
                ]
                if self.is_production or path not in ("/docs", "/redoc", "/openapi.json"):
                    extra.append(
                        (
                            b"content-security-policy",
                            b"default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
                        )
                    )
                if self.is_production:
                    extra.append(
                        (b"strict-transport-security", b"max-age=31536000; includeSubDomains")
                    )
                message = {**message, "headers": raw_headers + extra}
            await send(message)

        await self.app(scope, receive, send_with_headers)


class RequestIDMiddleware:
    """Pure ASGI middleware setting X-Request-ID on requests, logs, and responses."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = ""
        for k, v in scope.get("headers", []):
            if k.lower() == b"x-request-id":
                incoming = v.decode("latin-1").strip()
                break

        req_id = incoming if _SAFE_REQUEST_ID_RE.fullmatch(incoming) else uuid.uuid4().hex
        scope.setdefault("state", {})
        if isinstance(scope["state"], dict):
            scope["state"]["request_id"] = req_id

        token = request_id_ctx.set(req_id)

        async def send_with_req_id(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw_headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                raw_headers.append((b"x-request-id", req_id.encode("latin-1")))
                message = {**message, "headers": raw_headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_req_id)
        finally:
            request_id_ctx.reset(token)


async def _periodic_stale_cleanup_loop(interval_seconds: int = 900) -> None:
    """Periodically mark stale processing documents as failed."""
    while True:
        await asyncio.sleep(interval_seconds)
        db = SessionLocal()
        try:
            rag_service.cleanup_stuck_processing_documents(db)
        except Exception:
            logger.exception("Periodic stale-document cleanup failed")
        finally:
            db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize logging, embedding model, Qdrant collection, and periodic cleanup."""
    _configure_logging()

    rag_service.warmup_embedding_model()
    try:
        rag_service.ensure_collection_exists()
    except rag_service.VectorDimensionMismatchError:
        raise
    except rag_service.VectorStoreUnavailable:
        logger.warning(
            "Qdrant vector store is unavailable at startup; readiness will report 503 until connected."
        )

    db = SessionLocal()
    try:
        rag_service.cleanup_stuck_processing_documents(db)
    except Exception:
        logger.exception("Startup stale-document cleanup failed")
    finally:
        db.close()

    cleanup_task = asyncio.create_task(_periodic_stale_cleanup_loop())
    try:
        yield
    finally:
        cleanup_task.cancel()
        with suppress(asyncio.CancelledError):
            await cleanup_task
        rag_service.reset_qdrant_client()


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    is_prod = settings.ENVIRONMENT == "production"
    application = FastAPI(
        title=settings.PROJECT_NAME,
        docs_url=None if is_prod else "/docs",
        redoc_url=None if is_prod else "/redoc",
        openapi_url=None if is_prod else "/openapi.json",
        lifespan=lifespan,
    )

    application.state.limiter = limiter
    application.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_handler)  # type: ignore[arg-type]

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        req_id = getattr(request.state, "request_id", request_id_ctx.get())
        logger.exception("Unhandled server exception (request_id=%s)", req_id, exc_info=exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Internal server error", "request_id": req_id},
        )

    max_body_bytes = settings.MAX_UPLOAD_MB * 1024 * 1024 + 1024 * 1024
    has_wildcard_origin = any("*" in origin for origin in settings.FRONTEND_ORIGINS)

    # Middleware execution order (last-added runs outermost):
    # RequestID -> SecurityHeaders -> BodySizeLimit -> CORS -> TrustedHost
    application.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=settings.ALLOWED_HOSTS,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.FRONTEND_ORIGINS,
        allow_credentials=not has_wildcard_origin,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-Requested-With",
            "Accept",
            "Origin",
            "X-Request-ID",
        ],
    )
    application.add_middleware(BodySizeLimitMiddleware, max_body_bytes=max_body_bytes)
    application.add_middleware(SecurityHeadersMiddleware, is_production=is_prod)
    application.add_middleware(RequestIDMiddleware)

    application.include_router(auth.router)
    application.include_router(workspaces.router)
    application.include_router(chat.router)
    application.include_router(settings_router.router)

    @application.get("/health", tags=["health"])
    def health_check() -> dict[str, str]:
        """Liveness probe."""
        return {"status": "ok"}

    @application.get("/ready", tags=["health"])
    def readiness_check() -> JSONResponse:
        """Readiness probe verifying database and Qdrant connectivity."""
        db_ok = False
        qdrant_ok = False

        db = SessionLocal()
        try:
            db.execute(text("SELECT 1"))
            db_ok = True
        except Exception:
            logger.exception("Readiness DB check failed")
        finally:
            db.close()

        try:
            rag_service.check_qdrant_ready()
            qdrant_ok = True
        except Exception:
            logger.exception("Readiness Qdrant check failed")

        if db_ok and qdrant_ok:
            return JSONResponse(
                status_code=status.HTTP_200_OK,
                content={"status": "ready", "database": "ok", "vector_store": "ok"},
            )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "status": "not_ready",
                "database": "ok" if db_ok else "unavailable",
                "vector_store": "ok" if qdrant_ok else "unavailable",
            },
        )

    return application


app: FastAPI = create_app()
