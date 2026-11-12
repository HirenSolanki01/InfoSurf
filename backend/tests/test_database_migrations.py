"""Phase 5 tests: Alembic migrations, DB engine hardening, indexes, pagination, and account deletion."""

from __future__ import annotations

import inspect as pyinspect
from pathlib import Path
from typing import Any

from alembic.config import Config
from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from alembic import command
from app import database, main, models
from app.routers import auth as auth_router
from app.services import rag_service


def _auth_headers(client: TestClient, email: str, password: str = "Str0ng!Pass#2026") -> dict[str, str]:
    client.post("/api/auth/signup", json={"email": email, "password": password})
    res = client.post("/api/auth/login", json={"email": email, "password": password})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def test_alembic_upgrade_head_and_downgrade_base_with_indexes_and_constraints(
    tmp_path: Path,
) -> None:
    backend_dir = Path(__file__).resolve().parent.parent
    db_file = tmp_path / "alembic_roundtrip.db"
    db_url = f"sqlite:///{db_file.as_posix()}"

    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(cfg, "head")

    migrated_engine = create_engine(db_url)
    try:
        inspector = inspect(migrated_engine)
        tables = set(inspector.get_table_names())
        assert {
            "users",
            "refresh_tokens",
            "workspaces",
            "documents",
            "chat_messages",
        }.issubset(tables)

        user_cols = {col["name"] for col in inspector.get_columns("users")}
        assert {"is_active", "failed_login_count", "locked_until"}.issubset(user_cols)

        doc_cols = {col["name"] for col in inspector.get_columns("documents")}
        assert {"content_hash", "error_code", "updated_at"}.issubset(doc_cols)

        ws_cols = {col["name"] for col in inspector.get_columns("workspaces")}
        assert "updated_at" in ws_cols

        doc_indexes = {idx["name"]: idx["column_names"] for idx in inspector.get_indexes("documents")}
        assert doc_indexes.get("ix_documents_workspace_id") == ["workspace_id"]

        msg_indexes = {idx["name"]: idx["column_names"] for idx in inspector.get_indexes("chat_messages")}
        assert msg_indexes.get("ix_chat_messages_workspace_created") == ["workspace_id", "created_at"]

        ws_uniques = {uc["name"]: uc["column_names"] for uc in inspector.get_unique_constraints("workspaces")}
        assert ws_uniques.get("uq_workspaces_user_id_name") == ["user_id", "name"]
    finally:
        migrated_engine.dispose()

    command.downgrade(cfg, "base")
    downgraded_engine = create_engine(db_url)
    try:
        remaining = set(inspect(downgraded_engine).get_table_names())
        assert "users" not in remaining
        assert "workspaces" not in remaining
        assert "documents" not in remaining
    finally:
        downgraded_engine.dispose()


def test_database_engine_sqlite_pragma_postgres_pooling_and_no_runtime_create_all(
    tmp_path: Path,
    monkeypatch: MonkeyPatch,
) -> None:
    assert "create_all" not in pyinspect.getsource(main)

    sqlite_file = tmp_path / "pragma_check.db"
    sqlite_eng = database.build_engine(f"sqlite:///{sqlite_file.as_posix()}")
    try:
        with sqlite_eng.connect() as conn:
            fk_enabled = conn.execute(text("PRAGMA foreign_keys")).scalar()
            assert fk_enabled == 1
    finally:
        sqlite_eng.dispose()

    captured_pg: dict[str, Any] = {}

    def _spy_create_engine(url: str, **kwargs: Any) -> str:
        captured_pg["url"] = url
        captured_pg["kwargs"] = kwargs
        return "fake-pg-engine"

    monkeypatch.setattr(database, "create_engine", _spy_create_engine)
    pg_eng = database.build_engine("postgres://appuser:pass@pg.internal:5432/infosurf")
    assert pg_eng == "fake-pg-engine"
    assert captured_pg["url"] == "postgresql+psycopg://appuser:pass@pg.internal:5432/infosurf"
    assert captured_pg["kwargs"]["pool_pre_ping"] is True
    assert captured_pg["kwargs"]["pool_size"] >= 1
    assert captured_pg["kwargs"]["max_overflow"] >= 0


def test_workspace_unique_constraint_enforced_at_db_and_race_handled(
    client: TestClient,
    db_session: Session,
    monkeypatch: MonkeyPatch,
) -> None:
    headers = _auth_headers(client, "wsunique@example.com")
    user = db_session.query(models.User).filter(models.User.email == "wsunique@example.com").one()

    res = client.post("/api/workspaces", headers=headers, json={"name": "Alpha"})
    assert res.status_code == 201

    # DB constraint prevents duplicate (user_id, name) even directly in SQLAlchemy
    dup = models.Workspace(name="Alpha", user_id=user.id)
    db_session.add(dup)
    try:
        db_session.commit()
        raise AssertionError("Expected IntegrityError for duplicate workspace (user_id, name)")
    except IntegrityError:
        db_session.rollback()

    # Simulated race on commit returns 400 cleanly rather than crashing with 500
    orig_commit = db_session.commit
    call_count = {"n": 0}

    def _race_commit() -> None:
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise IntegrityError("INSERT INTO workspaces", {}, Exception("UNIQUE constraint failed"))
        orig_commit()

    monkeypatch.setattr(db_session, "commit", _race_commit)
    raced = client.post("/api/workspaces", headers=headers, json={"name": "Beta"})
    assert raced.status_code == 400
    assert "already exists" in raced.json()["detail"].lower()


def test_documents_and_chat_history_pagination_with_max_limit_100(
    client: TestClient,
    db_session: Session,
) -> None:
    headers = _auth_headers(client, "pager@example.com")
    ws_id = client.post("/api/workspaces", headers=headers, json={"name": "PageWS"}).json()["id"]

    for i in range(5):
        db_session.add(
            models.Document(
                name=f"doc-{i}.txt",
                source_type="website",
                source_url=f"https://example.com/{i}",
                content_text=f"Body {i}",
                status="active",
                workspace_id=ws_id,
            )
        )
        db_session.add(
            models.ChatMessage(
                workspace_id=ws_id,
                role="user" if i % 2 == 0 else "assistant",
                content=f"msg-{i}",
            )
        )
    db_session.commit()

    docs_page = client.get(
        f"/api/chat/{ws_id}/documents?offset=1&limit=2",
        headers=headers,
    )
    assert docs_page.status_code == 200
    assert [d["name"] for d in docs_page.json()] == ["doc-1.txt", "doc-2.txt"]

    hist_page = client.get(
        f"/api/chat/{ws_id}/history?offset=2&limit=2",
        headers=headers,
    )
    assert hist_page.status_code == 200
    assert [m["content"] for m in hist_page.json()] == ["msg-2", "msg-3"]

    assert client.get(f"/api/chat/{ws_id}/documents?limit=101", headers=headers).status_code == 422
    assert client.get(f"/api/chat/{ws_id}/history?limit=101", headers=headers).status_code == 422


def test_delete_account_removes_sql_data_and_all_user_vectors(
    client: TestClient,
    db_session: Session,
    monkeypatch: MonkeyPatch,
) -> None:
    headers_a = _auth_headers(client, "delete_me@example.com")
    headers_b = _auth_headers(client, "keep_me@example.com")

    ws_a1 = client.post("/api/workspaces", headers=headers_a, json={"name": "A1"}).json()["id"]
    ws_a2 = client.post("/api/workspaces", headers=headers_a, json={"name": "A2"}).json()["id"]
    ws_b = client.post("/api/workspaces", headers=headers_b, json={"name": "B1"}).json()["id"]

    user_a = db_session.query(models.User).filter(models.User.email == "delete_me@example.com").one()
    user_b = db_session.query(models.User).filter(models.User.email == "keep_me@example.com").one()

    doc_a = models.Document(
        name="a.txt",
        source_type="website",
        status="active",
        workspace_id=ws_a1,
        content_text="User A private knowledge about photonics.",
    )
    doc_b = models.Document(
        name="b.txt",
        source_type="website",
        status="active",
        workspace_id=ws_b,
        content_text="User B private knowledge about photonics.",
    )
    db_session.add_all([doc_a, doc_b])
    db_session.commit()
    db_session.refresh(doc_a)
    db_session.refresh(doc_b)

    rag_service.add_document_chunks(
        workspace_id=ws_a1,
        doc_id=doc_a.id,
        doc_name="a.txt",
        content="User A private knowledge about photonics.",
        source_type="website",
        user_id=user_a.id,
    )
    rag_service.add_document_chunks(
        workspace_id=ws_a2,
        doc_id=doc_a.id + 500,
        doc_name="a2.txt",
        content="User A second workspace about photonics.",
        source_type="website",
        user_id=user_a.id,
    )
    rag_service.add_document_chunks(
        workspace_id=ws_b,
        doc_id=doc_b.id,
        doc_name="b.txt",
        content="User B private knowledge about photonics.",
        source_type="website",
        user_id=user_b.id,
    )

    # Vector store outage aborts account deletion safely with 503
    orig_delete_user_vectors = auth_router.delete_user_vectors
    monkeypatch.setattr(
        auth_router,
        "delete_user_vectors",
        lambda **_kw: (_ for _ in ()).throw(rag_service.VectorStoreUnavailable("down")),
    )
    failed = client.delete("/api/auth/me", headers=headers_a)
    assert failed.status_code == 503
    assert db_session.query(models.User).filter(models.User.id == user_a.id).first() is not None

    # Restore vector deletion and delete User A account
    monkeypatch.setattr(auth_router, "delete_user_vectors", orig_delete_user_vectors)
    deleted = client.delete("/api/auth/me", headers=headers_a)
    assert deleted.status_code == 204
    assert client.get("/api/auth/me", headers=headers_a).status_code == 401

    assert db_session.query(models.User).filter(models.User.id == user_a.id).first() is None
    assert db_session.query(models.Workspace).filter(models.Workspace.user_id == user_a.id).count() == 0
    assert db_session.query(models.RefreshToken).filter(models.RefreshToken.user_id == user_a.id).count() == 0

    assert rag_service.search_workspace(ws_a1, "photonics", user_id=user_a.id) == []
    assert rag_service.search_workspace(ws_a2, "photonics", user_id=user_a.id) == []

    # User B data and vectors remain completely intact
    assert len(rag_service.search_workspace(ws_b, "photonics", user_id=user_b.id)) >= 1
