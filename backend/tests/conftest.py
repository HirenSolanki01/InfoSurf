"""Shared pytest fixtures for InfoSurf backend security and API tests."""

import os
import shutil
import tempfile
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

_TEST_TMP_DIR = Path(tempfile.mkdtemp(prefix="infosurf_test_"))

# Configure isolated test environment BEFORE importing app modules.
os.environ["ENVIRONMENT"] = "development"
os.environ["SECRET_KEY"] = "test_only_signing_key_with_plenty_of_entropy_9876543210"
os.environ["DATABASE_URL"] = f"sqlite:///{(_TEST_TMP_DIR / 'test_boot.db').as_posix()}"
os.environ["QDRANT_URL"] = ""
os.environ["QDRANT_API_KEY"] = ""
os.environ["QDRANT_PATH"] = str(_TEST_TMP_DIR / "qdrant")
os.environ["FRONTEND_ORIGINS"] = "http://localhost:5173"
os.environ["ALLOWED_HOSTS"] = "localhost,127.0.0.1,testserver"

from app.config import settings  # noqa: E402
from app.database import Base, attach_sqlite_foreign_keys_pragma, get_db  # noqa: E402
from app.limiter import limiter  # noqa: E402
from app.main import app  # noqa: E402
from app.services import rag_service  # noqa: E402
from tests.helpers import FakeEmbedder  # noqa: E402

SQLALCHEMY_TEST_DATABASE_URL = "sqlite://"

test_engine = create_engine(
    SQLALCHEMY_TEST_DATABASE_URL,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
attach_sqlite_foreign_keys_pragma(test_engine)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


@pytest.fixture(scope="session", autouse=True)
def cleanup_temp_dir() -> Generator[None]:
    """Remove temporary boot directories after the test session finishes."""
    yield
    rag_service.reset_qdrant_client()
    shutil.rmtree(_TEST_TMP_DIR, ignore_errors=True)


@pytest.fixture(autouse=True)
def reset_database_and_limits() -> Generator[None]:
    """Recreate DB tables, reset Qdrant state, and install deterministic FakeEmbedder."""
    rag_service.reset_qdrant_client()
    shutil.rmtree(settings.QDRANT_PATH, ignore_errors=True)
    rag_service._embedding_model = FakeEmbedder()
    Base.metadata.drop_all(bind=test_engine)
    Base.metadata.create_all(bind=test_engine)
    limiter._storage.reset()
    limiter.enabled = True
    yield
    rag_service.reset_qdrant_client()


@pytest.fixture()
def db_session() -> Generator[Session]:
    """Provide a SQLAlchemy session backed by the in-memory test database."""
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db_session: Session) -> Generator[TestClient]:
    """Provide a FastAPI TestClient wired to the isolated test DB session."""

    def _override_get_db() -> Generator[Session]:
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.clear()
