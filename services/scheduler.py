"""Persistent APScheduler reminder engine with quiet-hours deferral and retry handling."""

import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Callable

from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy.orm import Session

import database.session as db_session
from backend.config import get_settings
from database.models import CallLog, Reminder, Task, UserPreference
from services.guardrails import evaluate_call_policy, log_audit

logger = logging.getLogger(__name__)

# Type alias for call dispatcher: (db, reminder, task, pref) -> CallLog
CallDispatcher = Callable[[Session, Reminder, Task, UserPreference], CallLog]


class ReminderSchedulerService:
    """Manages persistent reminder jobs, quiet-hours deferrals, and call retries."""

    def __init__(
        self,
        database_url: str | None = None,
        use_memory_store: bool = False,
        session_factory=None,
    ):
        settings = get_settings()
        self.settings = settings
        self.session_factory = session_factory
        self._call_dispatcher: CallDispatcher | None = None

        if use_memory_store:
            jobstores = {"default": MemoryJobStore()}
        else:
            url = database_url or settings.database_url
            jobstores = {"default": SQLAlchemyJobStore(url=url)}

        self.scheduler = BackgroundScheduler(
            jobstores=jobstores,
            timezone="UTC",
            job_defaults={"coalesce": True, "max_instances": 1, "misfire_grace_time": 300},
        )
        self._started = False
        self._dispatch_lock = threading.Lock()
        self._in_flight_reminders: set[int] = set()

    def set_call_dispatcher(self, dispatcher: CallDispatcher) -> None:
        """Register the telephony call dispatcher."""
        self._call_dispatcher = dispatcher

    def start(self) -> None:
        """Start the background scheduler if not already running."""
        if not self._started:
            self.scheduler.start()
            self._started = True
            logger.info("JARVIS ReminderScheduler started.")

    def shutdown(self, wait: bool = False) -> None:
        """Shutdown the scheduler cleanly."""
        if self._started:
            self.scheduler.shutdown(wait=wait)
            self._started = False
            logger.info("JARVIS ReminderScheduler stopped.")

    @staticmethod
    def _job_id(reminder_id: int) -> str:
        return f"reminder_{reminder_id}"

    def schedule_reminder(self, reminder: Reminder) -> str:
        """Schedule (or reschedule) an APScheduler date job for a reminder."""
        run_at = reminder.scheduled_at
        if run_at.tzinfo is None:
            run_at = run_at.replace(tzinfo=timezone.utc)

        job_id = self._job_id(reminder.id)
        if self._started or self.scheduler.running:
            self.scheduler.add_job(
                execute_reminder_job,
                trigger="date",
                run_date=run_at,
                id=job_id,
                replace_existing=True,
                kwargs={"reminder_id": reminder.id},
            )
        return job_id

    def cancel_reminder_job(self, reminder_id: int) -> None:
        """Remove a scheduled job if it exists."""
        job_id = self._job_id(reminder_id)
        try:
            self.scheduler.remove_job(job_id)
        except Exception:
            pass

    def sync_pending_reminders(
        self, now_utc: datetime | None = None, missed_grace_minutes: int = 60
    ) -> dict:
        """Restore pending/deferred/in-progress reminders from DB into APScheduler on startup."""
        now = now_utc or datetime.now(timezone.utc)
        factory = self.session_factory or db_session.SessionLocal
        restored = 0
        recovered_missed = 0
        expired_missed = 0
        cancelled = 0

        with factory() as db:
            pending = (
                db.query(Reminder)
                .filter(Reminder.status.in_(("scheduled", "deferred", "in_progress")))
                .all()
            )
            for rem in pending:
                task = db.query(Task).filter(Task.id == rem.task_id).first()
                if not task or task.status in ("completed", "cancelled"):
                    rem.status = "cancelled"
                    self.cancel_reminder_job(rem.id)
                    cancelled += 1
                    continue

                if rem.status == "in_progress":
                    rem.status = "scheduled"

                sched_at = rem.scheduled_at
                if sched_at.tzinfo is None:
                    sched_at = sched_at.replace(tzinfo=timezone.utc)

                if sched_at > now:
                    self.schedule_reminder(rem)
                    restored += 1
                else:
                    overdue_minutes = (now - sched_at).total_seconds() / 60.0
                    if overdue_minutes <= missed_grace_minutes:
                        rem.scheduled_at = now + timedelta(seconds=3)
                        rem.status = "scheduled"
                        self.schedule_reminder(rem)
                        recovered_missed += 1
                        log_audit(
                            db,
                            "missed_reminder_recovered",
                            "scheduler",
                            {"reminder_id": rem.id, "task_id": task.id, "overdue_minutes": round(overdue_minutes, 1)},
                        )
                    else:
                        rem.status = "missed"
                        rem.last_error = (
                            f"Missed while backend was offline ({round(overdue_minutes)}m overdue)."
                        )
                        self.cancel_reminder_job(rem.id)
                        expired_missed += 1
                        log_audit(
                            db,
                            "missed_reminder_expired",
                            "scheduler",
                            {"reminder_id": rem.id, "task_id": task.id, "overdue_minutes": round(overdue_minutes, 1)},
                        )
            db.commit()

        summary = {
            "restored": restored,
            "recovered_missed": recovered_missed,
            "expired_missed": expired_missed,
            "cancelled": cancelled,
        }
        logger.info("Scheduler DB sync complete: %s", summary)
        return summary

    def process_reminder(
        self, reminder_id: int, now_utc: datetime | None = None, is_manual: bool = False
    ) -> dict:
        """Execute a reminder: enforce guardrails, place call or defer/retry."""
        with self._dispatch_lock:
            if reminder_id in self._in_flight_reminders:
                return {"status": "skipped_in_progress", "reminder_id": reminder_id}
            self._in_flight_reminders.add(reminder_id)

        try:
            now = now_utc or datetime.now(timezone.utc)
            factory = self.session_factory or db_session.SessionLocal
            with factory() as db:
                reminder = db.query(Reminder).filter(Reminder.id == reminder_id).first()
                if not reminder:
                    return {"status": "not_found", "reminder_id": reminder_id}
                if not is_manual and reminder.status in ("completed", "cancelled", "triggered", "in_progress"):
                    return {"status": f"skipped_{reminder.status}", "reminder_id": reminder_id}

                task = db.query(Task).filter(Task.id == reminder.task_id).first()
                if not task or (not is_manual and task.status in ("completed", "cancelled")):
                    reminder.status = "cancelled"
                    db.commit()
                    return {"status": "task_inactive", "reminder_id": reminder_id}

                pref = db.query(UserPreference).first()
                if not pref:
                    return {"status": "no_preferences", "reminder_id": reminder_id}

                decision = evaluate_call_policy(db, pref, now_utc=now, is_manual_test=is_manual)
                if not decision.allowed:
                    call_log = CallLog(
                        reminder_id=reminder.id,
                        task_id=task.id,
                        provider=self.settings.telephony_provider,
                        to_number=pref.phone_number,
                        direction="outbound",
                        status=decision.block_status or "blocked",
                        language_used=pref.preferred_language,
                        error_message=decision.reason,
                    )
                    db.add(call_log)

                    if decision.defer_until_utc:
                        reminder.status = "deferred"
                        reminder.scheduled_at = decision.defer_until_utc
                        reminder.last_error = decision.reason
                        db.commit()
                        self.schedule_reminder(reminder)
                    else:
                        reminder.status = "failed"
                        reminder.last_error = decision.reason
                        db.commit()

                    log_audit(
                        db,
                        "call_blocked",
                        "scheduler",
                        {"reminder_id": reminder.id, "reason": decision.reason, "status": call_log.status},
                    )
                    return {
                        "status": call_log.status,
                        "reason": decision.reason,
                        "deferred_to": decision.defer_until_utc.isoformat() if decision.defer_until_utc else None,
                    }

                if not self._call_dispatcher:
                    reminder.last_error = "No telephony dispatcher configured"
                    db.commit()
                    return {"status": "no_dispatcher", "reminder_id": reminder_id}

                prev_status = reminder.status
                reminder.status = "in_progress"
                db.commit()

                call_log = self._call_dispatcher(db, reminder, task, pref)
                if call_log.status in ("no_answer", "busy", "failed"):
                    if is_manual:
                        reminder.status = prev_status if prev_status == "scheduled" else "failed"
                        reminder.last_error = call_log.error_message or call_log.status
                        db.commit()
                        return {
                            "status": call_log.status,
                            "error": call_log.error_message or call_log.status,
                            "call_log_id": call_log.id,
                        }
                    if reminder.retry_count < reminder.max_retries:
                        reminder.retry_count += 1
                        retry_at = now + timedelta(minutes=self.settings.retry_delay_minutes)
                        reminder.next_retry_at = retry_at
                        reminder.scheduled_at = retry_at
                        reminder.status = "scheduled"
                        reminder.last_error = call_log.error_message or call_log.status
                        db.commit()
                        self.schedule_reminder(reminder)
                        return {
                            "status": "retry_scheduled",
                            "retry_count": reminder.retry_count,
                            "retry_at": retry_at.isoformat(),
                            "error": call_log.error_message,
                        }
                    else:
                        reminder.status = "failed"
                        reminder.last_error = call_log.error_message or f"Max retries exceeded ({call_log.status})"
                        db.commit()
                        return {
                            "status": "failed_max_retries",
                            "error": reminder.last_error,
                            "call_log_id": call_log.id,
                        }

                db.refresh(reminder)
                sched_at = reminder.scheduled_at
                if sched_at.tzinfo is None:
                    sched_at = sched_at.replace(tzinfo=timezone.utc)
                rescheduled_future = reminder.status == "scheduled" and sched_at > now + timedelta(seconds=5)
                if reminder.status not in ("completed", "cancelled") and not rescheduled_future:
                    reminder.status = "triggered"
                    db.commit()
                return {"status": call_log.status, "call_log_id": call_log.id}
        finally:
            with self._dispatch_lock:
                self._in_flight_reminders.discard(reminder_id)


_global_scheduler: ReminderSchedulerService | None = None


def get_scheduler() -> ReminderSchedulerService:
    """Return singleton scheduler service."""
    global _global_scheduler
    if _global_scheduler is None:
        _global_scheduler = ReminderSchedulerService()
    return _global_scheduler


def reset_scheduler() -> None:
    """Reset the singleton scheduler (used in tests or re-configuration)."""
    global _global_scheduler
    if _global_scheduler is not None:
        _global_scheduler.shutdown(wait=False)
        _global_scheduler = None


def execute_reminder_job(reminder_id: int) -> dict:
    """Top-level picklable job function for APScheduler."""
    return get_scheduler().process_reminder(reminder_id)
