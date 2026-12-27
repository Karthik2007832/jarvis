"""Tests for Tamil/English/Tanglish AI brain, scheduler retries, and spoken voice turns."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from database.models import CallLog, Reminder, Task, UserPreference
from integrations.telephony import MockTelephonyProvider
from services.ai_brain import AIBrain
from services.scheduler import ReminderSchedulerService
from services.voice_agent import VoiceSessionHandler


def test_tanglish_and_tamil_task_extraction():
    brain = AIBrain(api_key="")
    ref_ist = datetime(2026, 12, 18, 10, 0, tzinfo=ZoneInfo("Asia/Kolkata"))

    tanglish = brain.extract_task(
        "Naalaiku morning 9 AM ku electricity bill pay panna remind pannu",
        reference_ist=ref_ist,
    )
    assert tanglish.language == "tanglish"
    assert tanglish.date_ist == "2026-12-19"
    assert tanglish.time_ist == "09:00"
    assert tanglish.requires_confirmation is True
    assert tanglish.confirmation_action_type == "payment"

    tamil = brain.extract_task("நாளை காலை 8 மணிக்கு மருந்து சாப்பிட நினைவூட்டு", reference_ist=ref_ist)
    assert tamil.language == "tamil"
    assert tamil.date_ist == "2026-12-19"
    assert tamil.time_ist == "08:00"


def test_scheduler_mock_call_and_retry_on_no_answer(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from database.models import Base

    db_url = f"sqlite:///{tmp_path / 'sched.db'}"
    eng = create_engine(db_url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    SessionMaker = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    with SessionMaker() as db:
        db.add(
            UserPreference(
                user_name="Karthik",
                phone_number="+919876543210",
                call_consent_enabled=True,
                quiet_hours_enabled=False,
            )
        )
        task = Task(title="Doctor visit", status="pending", timezone="Asia/Kolkata")
        db.add(task)
        db.commit()
        db.refresh(task)

        rem = Reminder(
            task_id=task.id,
            scheduled_at=datetime.now(timezone.utc),
            status="scheduled",
            max_retries=2,
        )
        db.add(rem)
        db.commit()
        db.refresh(rem)
        rem_id = rem.id

    sched = ReminderSchedulerService(use_memory_store=True, session_factory=SessionMaker)

    def failing_dispatcher(db, reminder, task, pref):
        log = CallLog(
            reminder_id=reminder.id,
            task_id=task.id,
            provider="mock",
            to_number=pref.phone_number,
            status="no_answer",
            error_message="User did not pick up",
        )
        db.add(log)
        db.commit()
        db.refresh(log)
        return log

    sched.set_call_dispatcher(failing_dispatcher)
    res = sched.process_reminder(rem_id)
    assert res["status"] == "retry_scheduled"
    assert res["retry_count"] == 1

    # Now switch to MockTelephonyProvider (succeeds after cooldown)
    mock_provider = MockTelephonyProvider()
    sched.set_call_dispatcher(mock_provider.place_outbound_call)
    res2 = sched.process_reminder(rem_id, now_utc=datetime.now(timezone.utc) + timedelta(minutes=20))
    assert res2["status"] == "completed"


def test_spoken_reschedule_and_confirmation_gate(test_db_session):
    task = Task(title="Dentist checkup", status="pending", timezone="Asia/Kolkata")
    test_db_session.add(task)
    test_db_session.commit()
    test_db_session.refresh(task)

    handler = VoiceSessionHandler(ai_brain=AIBrain(api_key=""))
    res = handler.handle_spoken_turn(test_db_session, "30 minutes apram call pannu", task_id=task.id)
    assert res["intent"] == "reschedule_task"
    test_db_session.refresh(task)
    assert task.status == "postponed"

    # Booking requires explicit confirmation
    res_book = handler.handle_spoken_turn(test_db_session, "Book a flight ticket to Chennai tomorrow")
    assert res_book["requires_confirmation"] is True
    assert res_book["confirmation_id"] is not None
