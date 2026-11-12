"""Tests for Phase 2 Qdrant Cloud migration, multi-tenant isolation, resilience, and re-indexing."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pytest import LogCaptureFixture, MonkeyPatch
from qdrant_client.http import exceptions as qdrant_exceptions
from qdrant_client.http import models as qmodels
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.models import Document, User, Workspace
from app.services import rag_service
from scripts import reindex_to_qdrant_cloud
from tests.helpers import FakeEmbedder


def _signup_and_login(client: TestClient, email: str, password: str = "StrongPass!2026") -> tuple[int, str]:
    signup_res = client.post("/api/auth/signup", json={"email": email, "password": password})
    assert signup_res.status_code == 201
    user_id = signup_res.json()["id"]
    login_res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert login_res.status_code == 200
    return user_id, f"Bearer {login_res.json()['access_token']}"


def test_qdrant_client_cloud_config_dev_fallback_and_prod_fail_fast(
    monkeypatch: MonkeyPatch, caplog: LogCaptureFixture
) -> None:
    rag_service.reset_qdrant_client()

    # 1. Production without QDRANT_URL must fail fast
    monkeypatch.setattr(settings, "QDRANT_URL", None)
    monkeypatch.setattr(settings, "ENVIRONMENT", "production")
    with pytest.raises(rag_service.VectorStoreUnavailable):
        rag_service.get_qdrant_client()

    # 2. Development without QDRANT_URL falls back to local path and warns
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        monkeypatch.setattr(settings, "ENVIRONMENT", "development")
        local_client = rag_service.get_qdrant_client()
        assert local_client is not None
        assert "local Qdrant storage" in caplog.text

    rag_service.reset_qdrant_client()

    # 3. Cloud URL + SecretStr API key initializes remote client and redacts credentials/keys in logs
    captured_kwargs: dict[str, Any] = {}

    class _MockCloudClient:
        def __init__(self, **kwargs: Any) -> None:
            captured_kwargs.update(kwargs)

        def close(self) -> None:
            pass

    monkeypatch.setattr(rag_service, "QdrantClient", _MockCloudClient)
    monkeypatch.setattr(settings, "QDRANT_URL", "https://user:secretpass@cluster.cloud.qdrant.io:6333")
    monkeypatch.setattr(settings, "QDRANT_API_KEY", SecretStr("qdrant-super-secret-api-key-123"))

    caplog.clear()
    with caplog.at_level(logging.INFO):
        cloud_client = rag_service.get_qdrant_client()
        assert cloud_client is not None

    assert captured_kwargs["url"] == "https://user:secretpass@cluster.cloud.qdrant.io:6333"
    assert captured_kwargs["api_key"] == "qdrant-super-secret-api-key-123"
    assert captured_kwargs["timeout"] == settings.QDRANT_TIMEOUT_SECONDS
    assert "secretpass" not in caplog.text
    assert "qdrant-super-secret-api-key-123" not in caplog.text


def test_collection_bootstrap_creates_indexes_and_rejects_dim_mismatch(
    monkeypatch: MonkeyPatch,
) -> None:
    created_indexes: list[tuple[str, qmodels.PayloadSchemaType]] = []
    real_client = rag_service.get_qdrant_client()
    orig_create_payload_index = real_client.create_payload_index

    def _spy_create_payload_index(
        collection_name: str,
        field_name: str,
        field_schema: Any,
        **_kwargs: Any,
    ) -> Any:
        created_indexes.append((field_name, field_schema))
        return orig_create_payload_index(
            collection_name=collection_name,
            field_name=field_name,
            field_schema=field_schema,
        )

    monkeypatch.setattr(real_client, "create_payload_index", _spy_create_payload_index)
    rag_service._embedding_model = FakeEmbedder(dim=384)
    rag_service.ensure_collection_exists(force=True)

    # Idempotent second call succeeds cleanly
    rag_service.ensure_collection_exists(force=True)

    assert ("workspace_id", qmodels.PayloadSchemaType.INTEGER) in created_indexes
    assert ("doc_id", qmodels.PayloadSchemaType.INTEGER) in created_indexes
    assert ("user_id", qmodels.PayloadSchemaType.INTEGER) in created_indexes
    assert ("source_type", qmodels.PayloadSchemaType.KEYWORD) in created_indexes

    # Simulate an embedder dimension change vs existing collection (384 != 768)
    rag_service._embedding_model = FakeEmbedder(dim=768)
    with pytest.raises(rag_service.VectorDimensionMismatchError, match="Re-index"):
        rag_service.ensure_collection_exists(force=True)


def test_multi_tenant_isolation_user_a_cannot_retrieve_user_b_chunks() -> None:
    rag_service.add_document_chunks(
        workspace_id=101,
        doc_id=1,
        doc_name="tenant_a.txt",
        content="Alpha project roadmap uses quantum caching accelerators.",
        source_type="website",
        user_id=10,
    )
    rag_service.add_document_chunks(
        workspace_id=202,
        doc_id=2,
        doc_name="tenant_b.txt",
        content="Secret beta payroll vault token alpha_beta_gamma_999.",
        source_type="website",
        user_id=20,
    )

    # Even if user 10 somehow passes user 20's workspace_id, user_id filter blocks all hits
    cross_tenant_hits = rag_service.search_workspace(
        workspace_id=202,
        query="Secret beta payroll vault token alpha_beta_gamma_999",
        user_id=10,
        top_k=5,
        score_threshold=0.0,
    )
    assert cross_tenant_hits == []

    # Same workspace_id collision across users is also isolated by user_id
    rag_service.add_document_chunks(
        workspace_id=999,
        doc_id=3,
        doc_name="shared_ws_id_user_b.txt",
        content="Confidential merger code phoenix_delta_omega.",
        source_type="website",
        user_id=20,
    )
    user_a_hits = rag_service.search_workspace(
        workspace_id=999,
        query="Confidential merger code phoenix_delta_omega",
        user_id=10,
        top_k=5,
        score_threshold=0.0,
    )
    assert user_a_hits == []

    # Owner user 20 can retrieve their own chunks
    owner_hits = rag_service.search_workspace(
        workspace_id=999,
        query="Confidential merger code phoenix_delta_omega",
        user_id=20,
        top_k=5,
        score_threshold=0.0,
    )
    assert len(owner_hits) == 1
    assert owner_hits[0]["doc_id"] == 3


def test_deterministic_point_ids_and_content_hash_skips_reembedding(
    client: TestClient, db_session: Session
) -> None:
    embedder = rag_service._embedding_model
    assert isinstance(embedder, FakeEmbedder)

    id_1 = rag_service.deterministic_point_id(42, 0)
    id_2 = rag_service.deterministic_point_id(42, 0)
    id_3 = rag_service.deterministic_point_id(42, 1)
    assert id_1 == id_2
    assert id_1 != id_3

    content = "Deterministic indexing with SHA-256 content hashes avoids duplicate vectors."
    first_count = rag_service.add_document_chunks(
        workspace_id=1,
        doc_id=50,
        doc_name="spec.txt",
        content=content,
        source_type="website",
        user_id=1,
    )
    # Re-ingest same doc without existing hash: deterministic UUIDv5 keeps point count identical
    second_count = rag_service.add_document_chunks(
        workspace_id=1,
        doc_id=50,
        doc_name="spec.txt",
        content=content,
        source_type="website",
        user_id=1,
    )
    assert first_count == second_count == 1

    qclient = rag_service.get_qdrant_client()
    count_resp = qclient.count(collection_name=settings.QDRANT_COLLECTION, exact=True)
    assert count_resp.count == 1

    # Passing matching existing_content_hash skips model.encode completely
    calls_before = embedder.encode_calls
    skipped_count = rag_service.add_document_chunks(
        workspace_id=1,
        doc_id=50,
        doc_name="spec.txt",
        content=content,
        source_type="website",
        user_id=1,
        existing_content_hash=rag_service.compute_content_hash(content),
    )
    assert skipped_count == 1
    assert embedder.encode_calls == calls_before

    # Duplicate content via API endpoint skips re-embedding too
    _uid, header = _signup_and_login(client, "dedup@example.com")
    ws_id = client.post(
        "/api/workspaces",
        headers={"Authorization": header},
        json={"name": "DedupWS"},
    ).json()["id"]

    monkeypatch_pdf = b"%PDF-1.4 duplicate test bytes"
    from app.services import document_parser

    orig_validate_pdf = document_parser.validate_pdf_upload
    orig_parse_pdf = document_parser.parse_pdf
    document_parser.validate_pdf_upload = lambda _b, name: name  # type: ignore[assignment]
    document_parser.parse_pdf = lambda _b: "Repeated PDF text for deduplication verification."  # type: ignore[assignment]
    try:
        r1 = client.post(
            f"/api/chat/{ws_id}/upload",
            headers={"Authorization": header},
            files={"file": ("doc1.pdf", monkeypatch_pdf, "application/pdf")},
        )
        assert r1.status_code == 202
        calls_after_first = embedder.encode_calls

        r2 = client.post(
            f"/api/chat/{ws_id}/upload",
            headers={"Authorization": header},
            files={"file": ("doc1_copy.pdf", monkeypatch_pdf, "application/pdf")},
        )
        assert r2.status_code == 202
        assert embedder.encode_calls == calls_after_first
        docs_res = client.get(f"/api/chat/{ws_id}/documents", headers={"Authorization": header})
        assert docs_res.status_code == 200
        assert len(docs_res.json()) == 1
        assert docs_res.json()[0]["id"] == r1.json()["id"]
        stored_doc = db_session.query(Document).filter(Document.id == r1.json()["id"]).first()
        assert stored_doc is not None
        assert stored_doc.content_hash is not None
    finally:
        document_parser.validate_pdf_upload = orig_validate_pdf
        document_parser.parse_pdf = orig_parse_pdf


def test_batching_64_wait_true_and_tenacity_retry_to_503(
    client: TestClient, monkeypatch: MonkeyPatch
) -> None:
    rag_service.ensure_collection_exists()
    qclient = rag_service.get_qdrant_client()
    orig_upsert = qclient.upsert

    upsert_calls: list[tuple[int, bool]] = []
    attempts = {"count": 0}

    def _flaky_upsert(*, collection_name: str, points: list[Any], wait: bool = False) -> Any:
        attempts["count"] += 1
        if attempts["count"] <= 2:
            raise qdrant_exceptions.ResponseHandlingException(TimeoutError("transient timeout"))
        upsert_calls.append((len(points), wait))
        return orig_upsert(collection_name=collection_name, points=points, wait=wait)

    monkeypatch.setattr(qclient, "upsert", _flaky_upsert)

    # Create > 64 chunks (~130 chunks)
    large_content = "\n\n".join(f"Paragraph {i}: {'word ' * 110}" for i in range(130))
    total_chunks = rag_service.add_document_chunks(
        workspace_id=1,
        doc_id=77,
        doc_name="large.txt",
        content=large_content,
        source_type="website",
        user_id=1,
    )
    assert total_chunks > 64
    assert all(batch_len <= 64 and waited is True for batch_len, waited in upsert_calls)
    assert attempts["count"] >= 4  # 2 transient failures retried + batched upserts

    # Persistent failure raises VectorStoreUnavailable -> HTTP 503 on chat query
    _uid, header = _signup_and_login(client, "qdrant503@example.com")
    ws_id = client.post(
        "/api/workspaces",
        headers={"Authorization": header},
        json={"name": "OutageWS"},
    ).json()["id"]

    monkeypatch.setattr(
        qclient,
        "query_points",
        lambda **_kw: (_ for _ in ()).throw(
            qdrant_exceptions.ResponseHandlingException(ConnectionError("qdrant cloud down"))
        ),
    )
    res = client.post(
        f"/api/chat/{ws_id}/query",
        headers={"Authorization": header},
        json={"message": "anything"},
    )
    assert res.status_code == 503
    assert "qdrant cloud down" not in res.text


def test_score_threshold_and_pdf_page_chunk_metadata(client: TestClient) -> None:
    _uid, header = _signup_and_login(client, "searchmeta@example.com")
    ws_id = client.post(
        "/api/workspaces",
        headers={"Authorization": header},
        json={"name": "SearchMetaWS"},
    ).json()["id"]

    pdf_text = (
        "--- Page 1 ---\n"
        "FastAPI powers asynchronous Python APIs with automatic OpenAPI validation.\n\n"
        "--- Page 2 ---\n"
        "Qdrant stores normalized cosine similarity vectors and enforces tenant payload filters."
    )
    from app.services import document_parser

    orig_validate_pdf = document_parser.validate_pdf_upload
    orig_parse_pdf = document_parser.parse_pdf
    document_parser.validate_pdf_upload = lambda _b, name: name  # type: ignore[assignment]
    document_parser.parse_pdf = lambda _b: pdf_text  # type: ignore[assignment]
    try:
        up = client.post(
            f"/api/chat/{ws_id}/upload",
            headers={"Authorization": header},
            files={"file": ("guide.pdf", b"%PDF-1.4 sample", "application/pdf")},
        )
        assert up.status_code == 202
    finally:
        document_parser.validate_pdf_upload = orig_validate_pdf
        document_parser.parse_pdf = orig_parse_pdf

    # Relevant query includes chunk_index and inferred page metadata
    user = rag_service.search_workspace(
        workspace_id=ws_id,
        query="Qdrant cosine similarity vectors tenant filters",
        user_id=_uid,
        top_k=5,
    )
    assert len(user) >= 1
    assert user[0]["chunk_index"] == 0
    assert user[0]["page"] in (1, 2)

    # Unrelated query falls below score_threshold and triggers "not found in your sources"
    unrelated_res = client.post(
        f"/api/chat/{ws_id}/query",
        headers={"Authorization": header},
        json={"message": "xylophone baroque counterpoint conservatory"},
    )
    assert unrelated_res.status_code == 200
    assert "not find relevant information in your sources" in unrelated_res.json()["answer"].lower()


def test_workspace_delete_cleans_vectors_and_failed_ingestion_cleans_partial_vectors(
    client: TestClient, db_session: Session, monkeypatch: MonkeyPatch
) -> None:
    uid, header = _signup_and_login(client, "cleanup@example.com")
    ws_id = client.post(
        "/api/workspaces",
        headers={"Authorization": header},
        json={"name": "VectorCleanupWS"},
    ).json()["id"]

    rag_service.add_document_chunks(
        workspace_id=ws_id,
        doc_id=11,
        doc_name="notes.txt",
        content="Workspace vector cleanup verification payload.",
        source_type="website",
        user_id=uid,
    )
    assert (
        rag_service.search_workspace(
            workspace_id=ws_id,
            query="Workspace vector cleanup verification payload",
            user_id=uid,
            score_threshold=0.0,
        )
        != []
    )

    del_ws = client.delete(f"/api/workspaces/{ws_id}", headers={"Authorization": header})
    assert del_ws.status_code == 204
    assert (
        rag_service.search_workspace(
            workspace_id=ws_id,
            query="Workspace vector cleanup verification payload",
            user_id=uid,
            score_threshold=0.0,
        )
        == []
    )

    # Create a new workspace and simulate failure mid-upload
    ws2_id = client.post(
        "/api/workspaces",
        headers={"Authorization": header},
        json={"name": "FailCleanupWS"},
    ).json()["id"]

    cleanup_calls: list[tuple[int, int, int]] = []
    from app.services import document_parser, ingestion_service

    monkeypatch.setattr(document_parser, "validate_pdf_upload", lambda _b, name: name)
    monkeypatch.setattr(document_parser, "parse_pdf", lambda _b: "Sample parsed PDF content")
    monkeypatch.setattr(
        ingestion_service,
        "add_document_chunks",
        lambda **_kw: (_ for _ in ()).throw(
            rag_service.VectorStoreUnavailable("simulated outage")
        ),
    )
    monkeypatch.setattr(
        ingestion_service,
        "delete_document_vectors",
        lambda workspace_id, doc_id, user_id: cleanup_calls.append(
            (workspace_id, doc_id, user_id)
        ),
    )

    fail_up = client.post(
        f"/api/chat/{ws2_id}/upload",
        headers={"Authorization": header},
        files={"file": ("broken.pdf", b"%PDF-1.4 broken", "application/pdf")},
    )
    assert fail_up.status_code == 202
    assert len(cleanup_calls) == 1

    failed_doc = (
        db_session.query(Document)
        .filter(Document.workspace_id == ws2_id)
        .order_by(Document.id.desc())
        .first()
    )
    assert failed_doc is not None
    assert failed_doc.status == "failed"
    assert failed_doc.error_code == "VECTOR_STORE_UNAVAILABLE"


def test_cleanup_stuck_processing_documents(db_session: Session) -> None:
    user = User(email="stale@example.com", password_hash="not_used_in_this_test")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    ws = Workspace(name="StaleWS", user_id=user.id)
    db_session.add(ws)
    db_session.commit()
    db_session.refresh(ws)

    old_doc = Document(
        name="stuck.pdf",
        source_type="pdf",
        status="processing",
        workspace_id=ws.id,
        created_at=datetime.now(UTC) - timedelta(minutes=25),
    )
    fresh_doc = Document(
        name="active_job.pdf",
        source_type="pdf",
        status="processing",
        workspace_id=ws.id,
        created_at=datetime.now(UTC) - timedelta(minutes=2),
    )
    db_session.add_all([old_doc, fresh_doc])
    db_session.commit()
    db_session.refresh(old_doc)
    db_session.refresh(fresh_doc)

    cleaned = rag_service.cleanup_stuck_processing_documents(db_session, max_age_minutes=15)
    assert cleaned == 1

    db_session.refresh(old_doc)
    db_session.refresh(fresh_doc)
    assert old_doc.status == "failed"
    assert old_doc.error_code == "PROCESSING_TIMEOUT"
    assert fresh_doc.status == "processing"


def test_reindex_script_dry_run_and_resumable_execution(
    db_session: Session, monkeypatch: MonkeyPatch, tmp_path: Path
) -> None:
    user = User(email="reindex@example.com", password_hash="not_used")
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    ws = Workspace(name="ReindexWS", user_id=user.id)
    db_session.add(ws)
    db_session.commit()
    db_session.refresh(ws)

    d1 = Document(
        name="doc1.txt",
        source_type="website",
        content_text="Qdrant Cloud reindex first document about FastAPI.",
        status="active",
        workspace_id=ws.id,
    )
    d2 = Document(
        name="doc2.txt",
        source_type="website",
        content_text="Qdrant Cloud reindex second document about SQLAlchemy.",
        status="active",
        workspace_id=ws.id,
    )
    d_empty = Document(
        name="empty.txt",
        source_type="website",
        content_text="   ",
        status="failed",
        workspace_id=ws.id,
    )
    db_session.add_all([d1, d2, d_empty])
    db_session.commit()

    bound_session_local = sessionmaker(
        autocommit=False, autoflush=False, bind=db_session.get_bind()
    )
    monkeypatch.setattr(reindex_to_qdrant_cloud, "SessionLocal", bound_session_local)

    dry_stats = reindex_to_qdrant_cloud.reindex_documents(dry_run=True)
    assert dry_stats == {"scanned": 3, "indexed": 2, "skipped_empty": 1, "chunks": 2, "failed": 0}

    ckpt = tmp_path / "reindex.ckpt"
    live_stats = reindex_to_qdrant_cloud.reindex_documents(dry_run=False, checkpoint_file=ckpt)
    assert live_stats == {"scanned": 3, "indexed": 2, "skipped_empty": 1, "chunks": 2, "failed": 0}
    assert ckpt.exists()

    # Re-running with same checkpoint skips already processed rows
    resumed_stats = reindex_to_qdrant_cloud.reindex_documents(dry_run=False, checkpoint_file=ckpt)
    assert resumed_stats == {"scanned": 0, "indexed": 0, "skipped_empty": 0, "chunks": 0, "failed": 0}

    hits = rag_service.search_workspace(
        workspace_id=ws.id,
        query="SQLAlchemy second document",
        user_id=user.id,
        score_threshold=0.0,
    )
    assert any(hit["doc_id"] == d2.id for hit in hits)
