"""Tests for automatic scheduler DB sync, duplicate-call prevention, and real MCP voice rescheduling."""

import json
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app import create_app
from database.models import Base, CallLog, Reminder, Task, UserPreference
from database.session import get_db
from integrations.telephony import MockTelephonyProvider
from services.scheduler import ReminderSchedulerService, get_scheduler, reset_scheduler


def _setup_isolated_env(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'test_jarvis.db'}"
    eng = create_engine(db_url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    SessionMaker = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    def override_get_db():
        with SessionMaker() as db:
            yield db

    reset_scheduler()
    sched = get_scheduler()
    sched.session_factory = SessionMaker
    sched.start()
    return eng, SessionMaker, override_get_db, sched


def test_voice_reschedule_updates_db_and_scheduler_via_mcp(tmp_path):
    _eng, SessionMaker, override_get_db, sched = _setup_isolated_env(tmp_path)
    try:
        with SessionMaker() as db:
            db.add(UserPreference(user_name="Karthik", phone_number="+919876543210", call_consent_enabled=True))
            orig_utc = datetime.now(timezone.utc) + timedelta(minutes=10)
            task = Task(title="Pay electricity bill", status="pending", timezone="Asia/Kolkata", due_at=orig_utc)
            db.add(task)
            db.commit()
            db.refresh(task)
            rem = Reminder(task_id=task.id, scheduled_at=orig_utc, status="scheduled")
            db.add(rem)
            db.commit()
            db.refresh(rem)
            sched.schedule_reminder(rem)
            task_id, rem_id = task.id, rem.id

        app = create_app()
        app.dependency_overrides[get_db] = override_get_db
        client = TestClient(app)

        init_resp = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert init_resp.status_code == 200

        tools_resp = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tool_names = [t["name"] for t in tools_resp.json()["result"]["tools"]]
        assert "reschedule_task" in tool_names

        for expr in (
            "after 1 hour",
            "ஒரு மணி நேரம் கழித்து",
            "naalaiku 9 AM",
            "Intha task ah nalaiku morning 8 manikku change pannu.",
        ):
            call_resp = client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "reschedule_task",
                        "arguments": {"task_id": task_id, "new_time_text": expr},
                    },
                },
            )
            body = call_resp.json()
            assert body["result"]["isError"] is False
            payload = json.loads(body["result"]["content"][0]["text"])
            assert payload["success"] is True
            assert payload["task_id"] == task_id
            assert "IST" in payload["scheduled_at_ist"]

            with SessionMaker() as db:
                t = db.query(Task).filter(Task.id == task_id).first()
                r = db.query(Reminder).filter(Reminder.id == rem_id).first()
                assert t.status == "postponed"
                assert r.status == "scheduled"
                assert abs(t.due_at.replace(tzinfo=timezone.utc).timestamp() - datetime.fromisoformat(payload["scheduled_at_utc"]).timestamp()) < 2
                job = sched.scheduler.get_job(f"reminder_{rem_id}")
                assert job is not None
    finally:
        reset_scheduler()


def test_invalid_reschedule_date_or_time_rejected(tmp_path):
    _eng, SessionMaker, override_get_db, sched = _setup_isolated_env(tmp_path)
    try:
        with SessionMaker() as db:
            db.add(UserPreference(user_name="Karthik", phone_number="+919876543210", call_consent_enabled=True))
            orig_utc = datetime.now(timezone.utc) + timedelta(hours=2)
            task = Task(title="Check report", status="pending", timezone="Asia/Kolkata", due_at=orig_utc)
            db.add(task)
            db.commit()
            db.refresh(task)
            rem = Reminder(task_id=task.id, scheduled_at=orig_utc, status="scheduled")
            db.add(rem)
            db.commit()
            db.refresh(rem)
            task_id, rem_id = task.id, rem.id

        app = create_app()
        app.dependency_overrides[get_db] = override_get_db
        client = TestClient(app)

        for bad_expr in (
            "February 30 at 10 AM",
            "25:99",
            "yesterday at 9 AM",
            "Reschedule that task to tomorrow morning.",
            "not a valid time",
        ):
            resp = client.post(
                "/mcp",
                json={
                    "jsonrpc": "2.0",
                    "id": 10,
                    "method": "tools/call",
                    "params": {
                        "name": "reschedule_task",
                        "arguments": {"task_id": task_id, "new_time_text": bad_expr},
                    },
                },
            )
            res = resp.json()["result"]
            assert res["isError"] is True
            payload = json.loads(res["content"][0]["text"])
            assert payload["success"] is False
            assert payload["error"]

        with SessionMaker() as db:
            t = db.query(Task).filter(Task.id == task_id).first()
            r = db.query(Reminder).filter(Reminder.id == rem_id).first()
            assert t.status == "pending"
            assert abs(r.scheduled_at.replace(tzinfo=timezone.utc).timestamp() - orig_utc.timestamp()) < 2
    finally:
        reset_scheduler()


def test_scheduler_sync_restores_pending_and_handles_missed_on_restart(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'sync.db'}"
    eng = create_engine(db_url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    SessionMaker = sessionmaker(autocommit=False, autoflush=False, bind=eng)

    now = datetime.now(timezone.utc)
    with SessionMaker() as db:
        t_future = Task(title="Future task", status="pending", timezone="Asia/Kolkata")
        t_recent_missed = Task(title="Recently missed", status="pending", timezone="Asia/Kolkata")
        t_old_missed = Task(title="Old missed", status="pending", timezone="Asia/Kolkata")
        db.add_all([t_future, t_recent_missed, t_old_missed])
        db.commit()

        r_future = Reminder(task_id=t_future.id, scheduled_at=now + timedelta(minutes=20), status="scheduled")
        r_recent = Reminder(task_id=t_recent_missed.id, scheduled_at=now - timedelta(minutes=10), status="scheduled")
        r_old = Reminder(task_id=t_old_missed.id, scheduled_at=now - timedelta(hours=3), status="scheduled")
        db.add_all([r_future, r_recent, r_old])
        db.commit()
        ids = (r_future.id, r_recent.id, r_old.id)

    sched = ReminderSchedulerService(use_memory_store=True, session_factory=SessionMaker)
    sched.start()
    try:
        summary = sched.sync_pending_reminders(now_utc=now, missed_grace_minutes=60)
        assert summary["restored"] == 1
        assert summary["recovered_missed"] == 1
        assert summary["expired_missed"] == 1
        assert sched.scheduler.get_job(f"reminder_{ids[0]}") is not None
        assert sched.scheduler.get_job(f"reminder_{ids[1]}") is not None
        assert sched.scheduler.get_job(f"reminder_{ids[2]}") is None

        with SessionMaker() as db:
            old_rem = db.query(Reminder).filter(Reminder.id == ids[2]).first()
            assert old_rem.status == "missed"
    finally:
        sched.shutdown(wait=False)


def test_duplicate_call_prevented_for_same_reminder(tmp_path):
    db_url = f"sqlite:///{tmp_path / 'dup.db'}"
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
        task = Task(title="Take medicine", status="pending", timezone="Asia/Kolkata")
        db.add(task)
        db.commit()
        db.refresh(task)
        rem = Reminder(task_id=task.id, scheduled_at=datetime.now(timezone.utc), status="scheduled")
        db.add(rem)
        db.commit()
        db.refresh(rem)
        rem_id = rem.id

    sched = ReminderSchedulerService(use_memory_store=True, session_factory=SessionMaker)
    mock = MockTelephonyProvider()
    sched.set_call_dispatcher(lambda db, r, t, p: mock.place_outbound_call(db, r, t, p))

    first = sched.process_reminder(rem_id)
    second = sched.process_reminder(rem_id)
    assert first["status"] == "completed"
    assert second["status"] == "skipped_triggered"

    with SessionMaker() as db:
        assert db.query(CallLog).filter(CallLog.reminder_id == rem_id).count() == 1


def test_task_creation_12h_24h_and_invalid_time(tmp_path):
    from zoneinfo import ZoneInfo

    _eng, SessionMaker, override_get_db, sched = _setup_isolated_env(tmp_path)
    try:
        with SessionMaker() as db:
            db.add(UserPreference(user_name="Karthik", phone_number="+919876543210", call_consent_enabled=True))
            db.commit()

        app = create_app()
        app.dependency_overrides[get_db] = override_get_db
        client = TestClient(app)

        from backend.config import get_settings

        tok = client.post("/api/auth/token", json={"api_token": get_settings().jarvis_api_token}).json()["access_token"]
        headers = {"Authorization": f"Bearer {tok}"}

        future_date = (datetime.now(ZoneInfo("Asia/Kolkata")) + timedelta(days=1)).strftime("%Y-%m-%d")
        for time_str in ("8:20 PM", "08:20 PM", "20:20"):
            resp = client.post(
                "/api/tasks/nl",
                headers=headers,
                json={"text": "Take fish oil", "due_date": future_date, "due_time": time_str},
            )
            assert resp.status_code == 201, resp.text
            data = resp.json()["task"]
            assert data["due_at"] is not None
            dt_ist = datetime.fromisoformat(data["due_at"].replace("Z", "+00:00"))
            if dt_ist.tzinfo is None:
                dt_ist = dt_ist.replace(tzinfo=timezone.utc)
            dt_ist = dt_ist.astimezone(ZoneInfo("Asia/Kolkata"))
            assert dt_ist.hour == 20 and dt_ist.minute == 20
            rem_id = data["reminders"][0]["id"]
            assert sched.scheduler.get_job(f"reminder_{rem_id}") is not None

        bad_resp = client.post(
            "/api/tasks/nl",
            headers=headers,
            json={"text": "Take fish oil", "due_date": future_date, "due_time": "25:99"},
        )
        assert bad_resp.status_code == 422
    finally:
        reset_scheduler()
