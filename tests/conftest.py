"""Pytest fixtures with isolated temporary SQLite database and FastAPI TestClient."""

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app import create_app
from backend.config import get_settings
import database.session as db_session
from database.models import Base, UserPreference
from services.scheduler import reset_scheduler


@pytest.fixture()
def test_db_session(tmp_path: Path):
    db_file = tmp_path / "test_jarvis.db"
    url = f"sqlite:///{db_file}"
    engine = create_engine(url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with TestingSession() as session:
        pref = UserPreference(
            user_name="Karthik",
            phone_number="+919876543210",
            preferred_language="tanglish",
            timezone="Asia/Kolkata",
            call_consent_enabled=True,
            quiet_hours_enabled=True,
            quiet_hours_start="22:00",
            quiet_hours_end="07:00",
            max_calls_per_day=5,
            min_call_interval_minutes=15,
            stt_provider="mock",
            tts_provider="mock",
        )
        session.add(pref)
        session.commit()
        yield session


@pytest.fixture()
def client(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "api_test.db"
    db_url = f"sqlite:///{db_file}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JARVIS_API_TOKEN", "test-secret-token")
    monkeypatch.setenv("API_SECRET_KEY", "test-jwt-secret-key-at-least-32-bytes")
    monkeypatch.setenv("AUTH_ENABLED", "true")
    monkeypatch.setenv("TELEPHONY_PROVIDER", "mock")
    monkeypatch.setenv("GROQ_API_KEY", "")

    get_settings.cache_clear()
    reset_scheduler()
    db_session.engine = db_session.create_db_engine(db_url)
    db_session.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=db_session.engine)

    app = create_app()

    with TestClient(app) as test_client:
        yield test_client

    reset_scheduler()
    get_settings.cache_clear()


@pytest.fixture()
def auth_headers():
    return {"Authorization": "Bearer test-secret-token"}
