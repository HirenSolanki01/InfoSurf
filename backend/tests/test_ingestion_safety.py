"""Tests for Phase 3 ingestion safety: SSRF defense, resource limits, secret redaction, bugs, and async retry."""

from __future__ import annotations

import io
import socket
import stat
import time
import zipfile
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
import requests
from fastapi.testclient import TestClient
from pydantic import ValidationError
from pytest import MonkeyPatch
from sqlalchemy.orm import Session

from app.config import Settings, settings
from app.models import Document
from app.services import (
    document_parser,
    ingestion_service,
    llm_service,
    safe_http,
    secret_scanner,
)


def _auth_header(client: TestClient, email: str = "ingest@example.com") -> str:
    client.post("/api/auth/signup", json={"email": email, "password": "StrongPass!2026"})
    res = client.post("/api/auth/login", json={"email": email, "password": "StrongPass!2026"})
    assert res.status_code == 200
    return f"Bearer {res.json()['access_token']}"


def _create_workspace(client: TestClient, header: str, name: str = "SafeWS") -> int:
    res = client.post(
        "/api/workspaces",
        headers={"Authorization": header},
        json={"name": name},
    )
    assert res.status_code == 201
    return int(res.json()["id"])


@pytest.mark.parametrize(
    "blocked_url",
    [
        "http://127.0.0.1/secret",
        "http://localhost/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://10.0.0.1/internal",
        "http://172.16.5.4/internal",
        "http://192.168.1.10/router",
        "http://100.64.0.1/cgnat",
        "http://[fc00::1]/ula",
        "http://[fe80::1]/linklocal",
        "http://2130706433/",
        "http://0x7f000001/",
        "http://0177.0.0.1/",
        "file:///etc/passwd",
        "gopher://127.0.0.1:6379/_INFO",
        "https://user:pass@example.com/",
        "https://example.com:8443/admin",
    ],
)
def test_ssrf_blocks_internal_metadata_schemes_ports_creds_and_obfuscated_ips(
    blocked_url: str,
) -> None:
    with pytest.raises(safe_http.SSRFBlockedError):
        safe_http.validate_and_resolve_url(blocked_url)


def test_add_link_rejects_ssrf_synchronously_with_400(client: TestClient) -> None:
    header = _auth_header(client, "ssrf_api@example.com")
    ws_id = _create_workspace(client, header)

    res = client.post(
        f"/api/chat/{ws_id}/add-link",
        headers={"Authorization": header},
        json={"source_type": "website", "url": "http://169.254.169.254/latest/meta-data"},
    )
    assert res.status_code == 400


def test_ssrf_dns_rebinding_pins_resolved_ip_and_blocks_internal_redirect(
    monkeypatch: MonkeyPatch,
) -> None:
    calls = {"dns": 0}

    def _rebinding_dns(
        _host: str, _port: int, **_kwargs: Any
    ) -> list[tuple[Any, Any, int, str, tuple[str, int]]]:
        calls["dns"] += 1
        ip = "93.184.216.34" if calls["dns"] == 1 else "127.0.0.1"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 80))]

    monkeypatch.setattr(safe_http.socket, "getaddrinfo", _rebinding_dns)

    captured_adapters: list[Any] = []

    class _FakeResp:
        status_code = 200
        headers: ClassVar[dict[str, str]] = {"Content-Type": "text/html"}
        encoding = "utf-8"
        apparent_encoding = "utf-8"

        def iter_content(self, chunk_size: int = 65536) -> list[bytes]:
            _ = chunk_size
            return [b"<html><title>OK</title><body>Safe</body></html>"]

        def close(self) -> None:
            pass

    orig_mount = requests.Session.mount

    def _spy_mount(self: requests.Session, prefix: str, adapter: Any) -> None:
        if prefix == "https://":
            captured_adapters.append(adapter)
        orig_mount(self, prefix, adapter)

    monkeypatch.setattr(requests.Session, "mount", _spy_mount)
    monkeypatch.setattr(requests.Session, "get", lambda *_a, **_kw: _FakeResp())

    resp = safe_http.safe_get(
        "https://rebind.example.com/article",
        allowed_content_types=safe_http.WEB_ALLOWED_CONTENT_TYPES,
    )
    assert resp.status_code == 200
    assert calls["dns"] == 1
    assert len(captured_adapters) >= 2
    https_pool = captured_adapters[-1].poolmanager.pool_classes_by_scheme["https"]
    conn = https_pool.ConnectionCls("rebind.example.com", 443)
    assert conn._pinned_ip == "93.184.216.34"
    assert conn.host == "rebind.example.com"

    connected_targets: list[tuple[str, int]] = []

    def _fake_create_conn(address: tuple[str, int], *_a: Any, **_kw: Any) -> object:
        connected_targets.append(address)
        return object()

    monkeypatch.setattr(safe_http.urllib3.util.connection, "create_connection", _fake_create_conn)
    conn._new_conn()
    assert connected_targets == [("93.184.216.34", 443)]
    assert calls["dns"] == 1

    # Redirect to internal IP must be rejected cleanly
    monkeypatch.setattr(
        safe_http.socket,
        "getaddrinfo",
        lambda host, port, **_kw: [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                ("127.0.0.1" if "internal" in host else "93.184.216.34", port),
            )
        ],
    )

    class _RedirectResp:
        status_code = 302
        headers: ClassVar[dict[str, str]] = {"Location": "http://127.0.0.1/metadata"}
        encoding = "utf-8"

        def close(self) -> None:
            pass

    monkeypatch.setattr(requests.Session, "get", lambda *_a, **_kw: _RedirectResp())
    with pytest.raises(safe_http.SSRFBlockedError):
        safe_http.safe_get("https://public.example.com/start")


def test_safe_http_stream_limit_content_type_and_ssl_errors(monkeypatch: MonkeyPatch) -> None:
    monkeypatch.setattr(
        safe_http.socket,
        "getaddrinfo",
        lambda _host, port, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))],
    )

    class _BinaryResp:
        status_code = 200
        headers: ClassVar[dict[str, str]] = {"Content-Type": "application/octet-stream"}
        encoding = None

        def iter_content(self, chunk_size: int = 65536) -> list[bytes]:
            _ = chunk_size
            return [b"binary"]

        def close(self) -> None:
            pass

    monkeypatch.setattr(requests.Session, "get", lambda *_a, **_kw: _BinaryResp())
    with pytest.raises(safe_http.UnsupportedContentError):
        safe_http.safe_get(
            "https://example.com/file.bin",
            allowed_content_types=safe_http.WEB_ALLOWED_CONTENT_TYPES,
        )

    class _HugeResp:
        status_code = 200
        headers: ClassVar[dict[str, str]] = {"Content-Type": "text/plain"}
        encoding = "utf-8"
        apparent_encoding = "utf-8"

        def iter_content(self, chunk_size: int = 65536) -> list[bytes]:
            _ = chunk_size
            return [b"a" * 600, b"b" * 600]

        def close(self) -> None:
            pass

    monkeypatch.setattr(requests.Session, "get", lambda *_a, **_kw: _HugeResp())
    with pytest.raises(safe_http.ResponseTooLargeError):
        safe_http.safe_get(
            "https://example.com/huge.txt",
            allowed_content_types=safe_http.WEB_ALLOWED_CONTENT_TYPES,
            max_bytes=1000,
        )

    def _ssl_fail(*_a: Any, **_kw: Any) -> Any:
        raise requests.exceptions.SSLError("self-signed cert")

    monkeypatch.setattr(requests.Session, "get", _ssl_fail)
    with pytest.raises(safe_http.SafeHTTPError, match="SSL certificate verification failed"):
        safe_http.safe_get("https://expired.example.com/")


def test_pdf_validation_magic_bytes_encrypted_pages_timeout_and_sanitization(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    assert document_parser.sanitize_filename("../../evil\x00/folder\\my report?.pdf") == "my report_.pdf"

    header = _auth_header(client, "pdfsec@example.com")
    ws_id = _create_workspace(client, header)

    # Non-PDF bytes disguised with .pdf extension
    fake_pdf = client.post(
        f"/api/chat/{ws_id}/upload",
        headers={"Authorization": header},
        files={"file": ("malware.pdf", b"MZ\x90\x00not_a_pdf", "application/pdf")},
    )
    assert fake_pdf.status_code == 400
    assert "signature" in fake_pdf.json()["detail"].lower()

    # Oversized upload
    monkeypatch.setattr(settings, "MAX_UPLOAD_MB", 1)
    big_res = client.post(
        f"/api/chat/{ws_id}/upload",
        headers={"Authorization": header},
        files={"file": ("big.pdf", b"%PDF-1.4\n" + b"x" * (1024 * 1024 + 32), "application/pdf")},
    )
    assert big_res.status_code == 413
    monkeypatch.setattr(settings, "MAX_UPLOAD_MB", 15)

    # Encrypted PDF
    class _EncryptedPdf:
        is_encrypted = True
        pages: ClassVar[list[Any]] = []

    monkeypatch.setattr(document_parser, "PdfReader", lambda _stream: _EncryptedPdf())
    enc_res = client.post(
        f"/api/chat/{ws_id}/upload",
        headers={"Authorization": header},
        files={"file": ("secret.pdf", b"%PDF-1.4 encrypted", "application/pdf")},
    )
    assert enc_res.status_code == 400
    assert "encrypted" in enc_res.json()["detail"].lower()

    # Exceeds MAX_PDF_PAGES
    class _ManyPagesPdf:
        is_encrypted = False
        pages = [object()] * (settings.MAX_PDF_PAGES + 1)

    monkeypatch.setattr(document_parser, "PdfReader", lambda _stream: _ManyPagesPdf())
    pages_res = client.post(
        f"/api/chat/{ws_id}/upload",
        headers={"Authorization": header},
        files={"file": ("hugepages.pdf", b"%PDF-1.4 pages", "application/pdf")},
    )
    assert pages_res.status_code == 400
    assert "page limit" in pages_res.json()["detail"].lower()

    # Timeout during parsing
    monkeypatch.setattr(settings, "PDF_PARSE_TIMEOUT_SECONDS", 1)

    def _slow_extract(_b: bytes) -> str:
        time.sleep(1.5)
        return "too late"

    monkeypatch.setattr(document_parser, "_extract_pdf_pages_text", _slow_extract)
    with pytest.raises(ValueError, match="timed out"):
        document_parser.parse_pdf(b"%PDF-1.4 valid header")


def test_github_zip_blocks_traversal_symlinks_zip_bomb_and_env_deny_list(
    monkeypatch: MonkeyPatch,
) -> None:
    with pytest.raises(ValueError):
        document_parser.validate_github_repo_url("https://github.com/owner/..")

    def _make_zip(entries: list[tuple[str, bytes, int, int]]) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for path, data, ext_attr, compress_type in entries:
                zi = zipfile.ZipInfo(path)
                zi.external_attr = ext_attr
                zf.writestr(zi, data, compress_type=compress_type)
        return buf.getvalue()

    def _mock_zip_fetch(zip_payload: bytes) -> None:
        def _fake_safe_get(url: str, **_kw: Any) -> safe_http.SafeResponse:
            if "api.github.com" in url:
                return safe_http.SafeResponse(
                    status_code=200,
                    url=url,
                    headers={"Content-Type": "application/json"},
                    content=b'{"default_branch":"main"}',
                )
            return safe_http.SafeResponse(
                status_code=200,
                url=url,
                headers={"Content-Type": "application/zip"},
                content=zip_payload,
            )

        monkeypatch.setattr(document_parser, "safe_get", _fake_safe_get)

    # 1. Path traversal entry rejected
    traversal_zip = _make_zip([("repo-main/../../etc/passwd.py", b"print('hi')", 0, zipfile.ZIP_DEFLATED)])
    _mock_zip_fetch(traversal_zip)
    with pytest.raises(ValueError, match="traversal"):
        document_parser.parse_github_repo("https://github.com/owner/repo")

    # 2. Zip bomb high compression ratio rejected
    bomb_zip = _make_zip([("repo-main/huge.txt", b"A" * 2_000_000, 0, zipfile.ZIP_DEFLATED)])
    _mock_zip_fetch(bomb_zip)
    with pytest.raises(ValueError, match=r"compression ratio|uncompressed size"):
        document_parser.parse_github_repo("https://github.com/owner/repo")

    # 3. Deny-list (.env, private keys, credentials, secrets), lockfiles, minified & symlinks skipped
    symlink_attr = (stat.S_IFLNK | 0o777) << 16
    mixed_zip = _make_zip(
        [
            ("repo-main/.env", b"SECRET_KEY=topsecret", 0, zipfile.ZIP_DEFLATED),
            ("repo-main/.env.production", b"DB_PASS=secret", 0, zipfile.ZIP_DEFLATED),
            ("repo-main/certs/server.pem", b"-----BEGIN PRIVATE KEY-----", 0, zipfile.ZIP_DEFLATED),
            ("repo-main/config/my_secret_config.json", b'{"token":"abc"}', 0, zipfile.ZIP_DEFLATED),
            ("repo-main/credentials.yml", b"password: 123", 0, zipfile.ZIP_DEFLATED),
            ("repo-main/package-lock.json", b"{}", 0, zipfile.ZIP_DEFLATED),
            ("repo-main/dist/bundle.min.js", b"var a=1;", 0, zipfile.ZIP_DEFLATED),
            ("repo-main/symlink.py", b"/etc/passwd", symlink_attr, zipfile.ZIP_DEFLATED),
            ("repo-main/app/service.py", b"def run():\n    return 'ok'\n", 0, zipfile.ZIP_DEFLATED),
        ]
    )
    _mock_zip_fetch(mixed_zip)
    extracted = document_parser.parse_github_repo("https://github.com/owner/repo")
    assert [f["name"] for f in extracted] == ["app/service.py"]


def test_secret_scanner_redacts_secrets_before_indexing(
    client: TestClient, db_session: Session
) -> None:
    sample = (
        "AWS_KEY=AKIAIOSFODNN7EXAMPLE\n"
        "GOOGLE_KEY=AIzaSyDummyGoogleApiKey1234567890abcd\n"
        "OPENAI_KEY=sk-proj-abc1234567890xyz987654\n"
        "GH_TOKEN=ghp_1234567890abcdef1234567890abcdef1234\n"
        "JWT=eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTYifQ.signaturepart12345\n"
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEAtest\n-----END RSA PRIVATE KEY-----"
    )
    redacted, count = secret_scanner.redact_secrets(sample)
    assert count >= 6
    for secret in ("AKIAIOSFODNN7", "AIzaSyDummy", "sk-proj-", "ghp_12345", "eyJhbGciOiJIUzI1NiJ9", "MIIEowIBAAK"):
        assert secret not in redacted

    header = _auth_header(client, "redact@example.com")
    ws_id = _create_workspace(client, header)
    doc = Document(name="raw.txt", source_type="website", status="processing", workspace_id=ws_id)
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)

    ws_owner_id = doc.workspace.user_id
    indexed_doc = ingestion_service.ingest_document(
        db_session,
        doc_id=doc.id,
        workspace_id=ws_id,
        user_id=ws_owner_id,
        text_content="Project notes contain AIzaSyDummyGoogleApiKey1234567890abcd in text.",
    )
    assert indexed_doc.status == "active"
    assert "AIzaSyDummy" not in (indexed_doc.content_text or "")
    assert "[REDACTED_SECRET]" in (indexed_doc.content_text or "")


def test_youtube_meta_description_fallback_and_deterministic_api(
    monkeypatch: MonkeyPatch,
) -> None:
    def _mock_youtube_get(url: str, **_kw: Any) -> safe_http.SafeResponse:
        if "oembed" in url:
            return safe_http.SafeResponse(
                status_code=200,
                url=url,
                headers={"Content-Type": "application/json"},
                content=b'{"title":"Demo Video","author_name":"InfoSurf Channel"}',
            )
        return safe_http.SafeResponse(
            status_code=200,
            url=url,
            headers={"Content-Type": "text/html"},
            content=b'<html><head><meta name="description" content="Fallback description notes"></head></html>',
        )

    monkeypatch.setattr(document_parser, "safe_get", _mock_youtube_get)

    class _MockTranscriptApi:
        def fetch(self, _video_id: str) -> list[SimpleNamespace]:
            return [SimpleNamespace(text="First caption line"), SimpleNamespace(text="Second line")]

    monkeypatch.setattr(document_parser, "YouTubeTranscriptApi", _MockTranscriptApi)
    parsed = document_parser.parse_youtube_transcript("https://youtu.be/dQw4w9WgXcQ")
    assert parsed["title"] == "Demo Video"
    assert "First caption line" in parsed["content"]

    # Fallback HTML meta[name="description"] must work cleanly without TypeError
    class _NoCaptionsApi:
        def fetch(self, _video_id: str) -> list[Any]:
            raise RuntimeError("Transcript disabled")

    monkeypatch.setattr(document_parser, "YouTubeTranscriptApi", _NoCaptionsApi)
    fallback = document_parser.parse_youtube_transcript("https://youtu.be/dQw4w9WgXcQ")
    assert "Fallback description notes" in fallback["content"]


def test_ollama_allowlist_and_async_ingestion_retry_and_quota(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    strong = "a_very_strong_random_signing_key_with_over_32_characters_12345"
    with pytest.raises(ValidationError):
        Settings(  # type: ignore[call-arg]
            _env_file=None,
            ENVIRONMENT="production",
            SECRET_KEY=strong,  # type: ignore[arg-type]
            QDRANT_URL="https://cluster.cloud.qdrant.io:6333",
            QDRANT_API_KEY="qdrant-key-123",  # type: ignore[arg-type]
            FRONTEND_ORIGINS="https://app.example.com",  # type: ignore[arg-type]
            OLLAMA_BASE_URL="http://169.254.169.254:11434",
        )

    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(settings, "OLLAMA_BASE_URL", "http://169.254.169.254:11434")
    with pytest.raises(ValueError, match="allowlisted"):
        llm_service.get_validated_ollama_base_url()
    monkeypatch.setattr(settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(settings, "OLLAMA_BASE_URL", "http://localhost:11434")

    header = _auth_header(client, "retryflow@example.com")
    ws_id = _create_workspace(client, header)

    monkeypatch.setattr(
        ingestion_service,
        "validate_and_resolve_url",
        lambda u, **_kw: (u, "docs.example.com", 443, ["93.184.216.34"]),
    )

    attempts = {"count": 0}

    def _flaky_web(url: str) -> dict[str, str]:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise safe_http.SafeHTTPError("temporary upstream timeout")
        return {"title": "Docs", "content": "Indexed retry content.", "url": url}

    monkeypatch.setattr(document_parser, "parse_web_url", _flaky_web)

    queued = client.post(
        f"/api/chat/{ws_id}/add-link",
        headers={"Authorization": header},
        json={"source_type": "website", "url": "https://docs.example.com/guide"},
    )
    assert queued.status_code == 202
    doc_id = queued.json()[0]["id"]

    docs_after_fail = client.get(
        f"/api/chat/{ws_id}/documents", headers={"Authorization": header}
    ).json()
    assert docs_after_fail[0]["status"] == "failed"
    assert docs_after_fail[0]["error_code"] == "FETCH_FAILED"

    retry_res = client.post(
        f"/api/chat/{ws_id}/documents/{doc_id}/retry",
        headers={"Authorization": header},
    )
    assert retry_res.status_code == 202

    docs_after_retry = client.get(
        f"/api/chat/{ws_id}/documents", headers={"Authorization": header}
    ).json()
    assert docs_after_retry[0]["status"] == "active"
    assert docs_after_retry[0]["error_code"] is None

    # Quota limit returns 400
    monkeypatch.setattr(settings, "MAX_DOCS_PER_WORKSPACE", 1)
    quota_res = client.post(
        f"/api/chat/{ws_id}/add-link",
        headers={"Authorization": header},
        json={"source_type": "website", "url": "https://docs.example.com/second"},
    )
    assert quota_res.status_code == 400
    assert "limit" in quota_res.json()["detail"].lower()
