"""SQLAlchemy engine configuration supporting SQLite (dev/test) and PostgreSQL (production)."""

from __future__ import annotations

import sqlite3
from collections.abc import Generator
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, declarative_base, sessionmaker

from app.config import settings


def normalize_database_url(raw_url: str) -> str:
    """Normalize PostgreSQL URLs to use the installed psycopg v3 SQLAlchemy dialect."""
    cleaned = raw_url.strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    return cleaned


def attach_sqlite_foreign_keys_pragma(target_engine: Engine) -> None:
    """Enable SQLite PRAGMA foreign_keys=ON on every DBAPI connection."""

    @event.listens_for(target_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
        if isinstance(dbapi_connection, sqlite3.Connection):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()


def build_engine(database_url: str) -> Engine:
    """Build a SQLAlchemy Engine tuned for SQLite or PostgreSQL."""
    normalized_url = normalize_database_url(database_url)
    if normalized_url.startswith("sqlite"):
        sqlite_engine = create_engine(
            normalized_url,
            connect_args={"check_same_thread": False},
        )
        attach_sqlite_foreign_keys_pragma(sqlite_engine)
        return sqlite_engine

    return create_engine(
        normalized_url,
        pool_pre_ping=True,
        pool_size=settings.DB_POOL_SIZE,
        max_overflow=settings.DB_MAX_OVERFLOW,
        pool_recycle=settings.DB_POOL_RECYCLE_SECONDS,
    )


engine = build_engine(settings.DATABASE_URL)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db() -> Generator[Session]:
    """Yield a scoped SQLAlchemy Session for a single HTTP request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
