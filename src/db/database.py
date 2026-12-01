"""Khởi tạo SQLAlchemy engine, SessionLocal, Base và dependency ``get_db()``."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from src import config

_is_sqlite = config.DATABASE_URL.startswith("sqlite")
if _is_sqlite:
    config.APP_DB_PATH.parent.mkdir(parents=True, exist_ok=True)

_connect_args: dict[str, Any] = {"check_same_thread": False} if _is_sqlite else {}
engine = create_engine(
    config.DATABASE_URL,
    connect_args=_connect_args,
    future=True,
)

if _is_sqlite:
    @event.listens_for(engine, "connect")
    def _enable_sqlite_fk(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    """Lớp cơ sở cho toàn bộ ORM models của ``data/app.db``."""


def init_db() -> None:
    """Tạo toàn bộ bảng ứng dụng nếu chưa tồn tại (an toàn khi gọi lặp lại)."""
    # Import models để SQLAlchemy đăng ký đầy đủ metadata trước khi create_all
    import src.db.models  # noqa: F401

    Base.metadata.create_all(bind=engine)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency cung cấp SQLAlchemy Session theo vòng đời request."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
