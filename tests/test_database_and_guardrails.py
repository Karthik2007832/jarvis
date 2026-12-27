"""Tests for database persistence, consent controls, quiet hours, and frequency caps."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from database.models import CallLog, Task, UserPreference
from services.guardrails import evaluate_call_policy


def test_task_persistence(test_db_session):
    task = Task(
        title="Pay electricity bill",
        language="tanglish",
        timezone="Asia/Kolkata",
        status="pending",
    )
    test_db_session.add(task)
    test_db_session.commit()
    test_db_session.refresh(task)

    fetched = test_db_session.query(Task).filter(Task.id == task.id).first()
    assert fetched is not None
    assert fetched.title == "Pay electricity bill"
    assert fetched.timezone == "Asia/Kolkata"


def test_consent_blocks_outbound_call(test_db_session):
    pref = test_db_session.query(UserPreference).first()
    pref.call_consent_enabled = False
    test_db_session.commit()

    decision = evaluate_call_policy(test_db_session, pref)
    assert decision.allowed is False
    assert decision.block_status == "blocked_no_consent"


def test_quiet_hours_defers_call(test_db_session):
    pref = test_db_session.query(UserPreference).first()
    ist = ZoneInfo("Asia/Kolkata")
    night_utc = datetime(2026, 12, 20, 23, 0, tzinfo=ist).astimezone(timezone.utc)

    decision = evaluate_call_policy(test_db_session, pref, now_utc=night_utc)
    assert decision.allowed is False
    assert decision.block_status == "blocked_quiet_hours"
    assert decision.defer_until_utc is not None


def test_daily_frequency_limit(test_db_session):
    pref = test_db_session.query(UserPreference).first()
    pref.max_calls_per_day = 2
    pref.quiet_hours_enabled = False
    test_db_session.commit()

    ist = ZoneInfo("Asia/Kolkata")
    noon_utc = datetime(2026, 12, 20, 12, 0, tzinfo=ist).astimezone(timezone.utc)

    for i in range(2):
        test_db_session.add(
            CallLog(
                provider="mock",
                to_number=pref.phone_number,
                status="completed",
                created_at=noon_utc,
            )
        )
    test_db_session.commit()

    decision = evaluate_call_policy(test_db_session, pref, now_utc=noon_utc)
    assert decision.allowed is False
    assert decision.block_status == "blocked_frequency_limit"
