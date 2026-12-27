"""SQLAlchemy engine and session management with SQLite and PostgreSQL/Supabase support."""

from collections.abc import Generator
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from backend.config import get_settings
from database.models import Base, UserPreference


def create_db_engine(database_url: str | None = None):
    """Create a SQLAlchemy engine configured for SQLite or PostgreSQL."""
    settings = get_settings()
    url = database_url or settings.database_url
    connect_args: dict[str, Any] = {}
    engine_kwargs: dict[str, Any] = {"pool_pre_ping": True}

    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    else:
        engine_kwargs["pool_size"] = 5
        engine_kwargs["max_overflow"] = 10

    eng = create_engine(url, connect_args=connect_args, **engine_kwargs)

    if url.startswith("sqlite"):
        @event.listens_for(eng, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

    return eng


engine = create_db_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def init_db(target_engine=None) -> None:
    """Create tables and ensure default user preferences row exists."""
    eng = target_engine or engine
    Base.metadata.create_all(bind=eng)

    settings = get_settings()
    LocalSession = sessionmaker(autocommit=False, autoflush=False, bind=eng)
    with LocalSession() as db:
        pref = db.query(UserPreference).first()
        if pref is None:
            pref = UserPreference(
                user_name=settings.default_user_name,
                phone_number=settings.default_user_phone,
                preferred_language=settings.default_language,
                timezone=settings.default_timezone,
                call_consent_enabled=settings.call_consent_default,
                quiet_hours_enabled=True,
                quiet_hours_start=settings.quiet_hours_start,
                quiet_hours_end=settings.quiet_hours_end,
                max_calls_per_day=settings.max_calls_per_day,
                min_call_interval_minutes=settings.min_call_interval_minutes,
                stt_provider=settings.stt_provider,
                tts_provider=settings.tts_provider,
            )
            db.add(pref)
            db.commit()


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
