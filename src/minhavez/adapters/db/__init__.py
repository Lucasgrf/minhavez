"""PostgreSQL 16 + SQLAlchemy 2 persistence adapters for MinhaVez."""

from minhavez.adapters.db.models import Base
from minhavez.adapters.db.repository import (
    PostgresExtractionCache,
    SqlAlchemyDailyPipelineRepository,
    SqlAlchemyOutboxRepository,
    SqlAlchemyPipelineUnitOfWork,
)
from minhavez.adapters.db.session import (
    create_db_engine,
    create_session_factory,
    normalize_database_url,
)

__all__ = [
    "Base",
    "PostgresExtractionCache",
    "SqlAlchemyDailyPipelineRepository",
    "SqlAlchemyOutboxRepository",
    "SqlAlchemyPipelineUnitOfWork",
    "create_db_engine",
    "create_session_factory",
    "normalize_database_url",
]
