"""SQLAlchemy 2 Engine and Session factory helpers for PostgreSQL + psycopg3."""

from __future__ import annotations

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def normalize_database_url(database_url: str) -> str:
    """Normalize standard PostgreSQL URLs to use the psycopg3 SQLAlchemy dialect."""
    cleaned = database_url.strip()
    if not cleaned:
        raise ValueError("DATABASE_URL must be a non-empty PostgreSQL connection URI.")
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned.removeprefix("postgres://")
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned.removeprefix("postgresql://")
    return cleaned


def create_db_engine(database_url: str, *, echo: bool = False) -> Engine:
    """Create a SQLAlchemy 2 Engine with pre-ping connection health checks."""
    return create_engine(
        normalize_database_url(database_url),
        echo=echo,
        pool_pre_ping=True,
        future=True,
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a session factory configured for explicit transaction management."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
