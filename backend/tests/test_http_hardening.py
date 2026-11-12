"""Tests for HTTP security headers, body size limits, error handling, and Phase 1 API contracts."""

from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy.orm import Session

from app.config import settings
from app.models import Document, User, Workspace
from app.routers import chat as chat_router
from app.services import llm_service, rag_service


def _auth_header_for(client: TestClient, email: str, password: str = "TestUserPass!2026") -> str:
    client.post("/api/auth/signup", json={"email": email, "password": password})
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200
    return f"Bearer {res.json()['access_token']}"


def test_security_headers_and_request_id_present(client: TestClient) -> None:
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert res.headers["X-Frame-Options"] == "DENY"
    assert res.headers["Referrer-Policy"] == "no-referrer"
    assert "Permissions-Policy" in res.headers
    assert "Content-Security-Policy" in res.headers
    assert "X-Request-ID" in res.headers


def test_trusted_host_and_cors_policies(client: TestClient) -> None:
    bad_host = client.get("/health", headers={"Host": "evil.attacker.com"})
    assert bad_host.status_code == 400

    good_cors = client.options(
        "/api/auth/login",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert good_cors.headers.get("access-control-allow-origin") == "http://localhost:5173"

    bad_cors = client.options(
        "/api/auth/login",
        headers={
            "Origin": "https://evil.attacker.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert "access-control-allow-origin" not in bad_cors.headers


def test_body_size_limit_returns_413(client: TestClient) -> None:
    oversized_bytes = (settings.MAX_UPLOAD_MB + 2) * 1024 * 1024
    res = client.post(
        "/api/auth/login",
        content=b"x" * 64,
        headers={"Content-Length": str(oversized_bytes), "Content-Type": "application/json"},
    )
    assert res.status_code == 413


def test_readiness_endpoint_handles_qdrant_failure_without_leaking_error(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    ok_res = client.get("/ready")
    assert ok_res.status_code == 200

    class _BrokenQdrantClient:
        def get_collections(self) -> None:
            raise RuntimeError("sensitive internal connection string leak")

    monkeypatch.setattr(rag_service, "get_qdrant_client", lambda: _BrokenQdrantClient())
    fail_res = client.get("/ready")
    assert fail_res.status_code == 503
    assert "sensitive internal" not in fail_res.text


def test_global_exception_handler_hides_stack_trace(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    auth_header = _auth_header_for(client, "errtest@example.com")
    ws_res = client.post(
        "/api/workspaces",
        headers={"Authorization": auth_header},
        json={"name": "ErrWorkspace"},
    )
    ws_id = ws_res.json()["id"]

    def _explode(*_args: object, **_kwargs: object) -> list:
        raise RuntimeError("secret_db_dsn=postgres://user:pass@host/db")

    monkeypatch.setattr(chat_router, "search_workspace", _explode)
    res = client.post(
        f"/api/chat/{ws_id}/query",
        headers={"Authorization": auth_header},
        json={"message": "hello"},
    )
    assert res.status_code == 500
    body = res.json()
    assert body["detail"] == "Internal server error"
    assert "request_id" in body
    assert "secret_db_dsn" not in res.text


def test_document_response_omits_content_text_and_content_endpoint_is_owner_only(
    client: TestClient, db_session: Session
) -> None:
    user_a_header = _auth_header_for(client, "owner_a@example.com")
    user_b_header = _auth_header_for(client, "owner_b@example.com")

    owner_a = db_session.query(User).filter(User.email == "owner_a@example.com").first()
    assert owner_a is not None
    ws = Workspace(name="PrivateWS", user_id=owner_a.id)
    db_session.add(ws)
    db_session.commit()
    db_session.refresh(ws)

    doc = Document(
        name="secret.pdf",
        source_type="pdf",
        content_text="CONFIDENTIAL TEXT CONTENT 1234567890",
        status="active",
        workspace_id=ws.id,
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)

    list_res = client.get(
        f"/api/chat/{ws.id}/documents",
        headers={"Authorization": user_a_header},
    )
    assert list_res.status_code == 200
    assert "content_text" not in list_res.json()[0]

    # Owner can fetch paginated content
    content_res = client.get(
        f"/api/chat/{ws.id}/documents/{doc.id}/content?offset=0&limit=12",
        headers={"Authorization": user_a_header},
    )
    assert content_res.status_code == 200
    assert content_res.json()["content"] == "CONFIDENTIAL"
    assert content_res.json()["truncated"] is True

    # Non-owner cannot read content
    idor_res = client.get(
        f"/api/chat/{ws.id}/documents/{doc.id}/content",
        headers={"Authorization": user_b_header},
    )
    assert idor_res.status_code == 404


def test_chat_query_rejects_model_settings_and_disallowed_models(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    auth_header = _auth_header_for(client, "chatsec@example.com")
    ws_id = client.post(
        "/api/workspaces",
        headers={"Authorization": auth_header},
        json={"name": "ChatWS"},
    ).json()["id"]

    # Passing legacy model_settings with client apiKey must be rejected
    rejected = client.post(
        f"/api/chat/{ws_id}/query",
        headers={"Authorization": auth_header},
        json={
            "message": "Hi",
            "model_settings": {"provider": "openai", "apiKey": "sk-client-secret"},
        },
    )
    assert rejected.status_code == 422

    # Disallowed model name must be rejected
    bad_model = client.post(
        f"/api/chat/{ws_id}/query",
        headers={"Authorization": auth_header},
        json={"message": "Hi", "provider": "openai", "model": "evil-custom-model"},
    )
    assert bad_model.status_code == 400

    # Providers endpoint returns allowlist without any secrets
    providers_res = client.get(
        "/api/settings/providers",
        headers={"Authorization": auth_header},
    )
    assert providers_res.status_code == 200
    assert "local" in providers_res.json()["providers"]

    # LLM failure does not leak raw exception details
    monkeypatch.setattr(
        chat_router,
        "search_workspace",
        lambda *_args, **_kwargs: [
            {
                "doc_id": 1,
                "doc_name": "doc.txt",
                "source_type": "website",
                "source_url": "https://example.com",
                "text": "InfoSurf uses FastAPI and Qdrant.",
            }
        ],
    )
    monkeypatch.setattr(
        llm_service.requests,
        "post",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("upstream secret token=xyz123")
        ),
    )
    chat_res = client.post(
        f"/api/chat/{ws_id}/query",
        headers={"Authorization": auth_header},
        json={"message": "What does InfoSurf use?", "provider": "ollama", "model": "llama3.1"},
    )
    assert chat_res.status_code == 503
    assert "xyz123" not in chat_res.text
    assert "offline matcher" not in chat_res.text.lower()


def test_chat_query_rate_limit_returns_429(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    auth_header = _auth_header_for(client, "chatlimit@example.com")
    ws_id = client.post(
        "/api/workspaces",
        headers={"Authorization": auth_header},
        json={"name": "RateWS"},
    ).json()["id"]

    monkeypatch.setattr(chat_router, "search_workspace", lambda *_args, **_kwargs: [])

    for _ in range(30):
        ok_res = client.post(
            f"/api/chat/{ws_id}/query",
            headers={"Authorization": auth_header},
            json={"message": "ping"},
        )
        assert ok_res.status_code == 200

    limited = client.post(
        f"/api/chat/{ws_id}/query",
        headers={"Authorization": auth_header},
        json={"message": "ping"},
    )
    assert limited.status_code == 429
    assert "Retry-After" in limited.headers

