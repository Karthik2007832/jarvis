"""LiveKit Agents conversational voice worker & spoken turn handler."""

import json
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from backend.config import get_settings
from database.models import ConfirmationRequest, Reminder, Task, UserPreference
from services.ai_brain import AIBrain, ConversationDecision
from services.guardrails import log_audit
from services.scheduler import get_scheduler
from services.timezone_utils import now_ist, parse_date_time_ist, to_ist

logger = logging.getLogger(__name__)


class VoiceSessionHandler:
    """Executes spoken intents (reschedule, cancel, complete, confirm) against the DB."""

    def __init__(self, ai_brain: AIBrain | None = None):
        self.ai_brain = ai_brain or AIBrain()

    def reschedule_task(
        self,
        db: Session,
        task_id: int,
        new_time_text: str | None = None,
        new_date_ist: str | None = None,
        new_time_ist: str | None = None,
        minutes: int | None = None,
    ) -> dict:
        """Strictly validate and reschedule a task in DB + APScheduler (Asia/Kolkata)."""
        task = db.query(Task).filter(Task.id == task_id).first()
        if not task:
            return {"success": False, "error": f"Task #{task_id} not found."}
        if task.status in ("completed", "cancelled"):
            return {"success": False, "error": f"Task #{task_id} is already {task.status}."}

        pref = db.query(UserPreference).first()
        tz_name = (pref.timezone if pref else None) or task.timezone or "Asia/Kolkata"
        now_utc = datetime.now(timezone.utc)

        new_utc: datetime | None = None
        if new_date_ist or new_time_ist:
            try:
                new_utc = parse_date_time_ist(new_date_ist, new_time_ist, tz_name, strict=True)
            except ValueError as exc:
                return {"success": False, "error": str(exc)}
        elif minutes is not None:
            if minutes < 1 or minutes > 10080:
                return {"success": False, "error": "Reschedule minutes must be between 1 and 10080."}
            new_utc = now_utc + timedelta(minutes=minutes)
        elif new_time_text:
            new_utc, err = self.ai_brain.parse_reschedule_expression(new_time_text, timezone_name=tz_name)
            if err:
                return {"success": False, "error": err}
        else:
            return {"success": False, "error": "No new date or time provided for rescheduling."}

        if new_utc is None or new_utc <= now_utc:
            return {"success": False, "error": "New scheduled time must be in the future."}

        task.status = "postponed"
        task.due_at = new_utc
        scheduled_rems: list[Reminder] = []
        for rem in task.reminders:
            if rem.status in ("scheduled", "triggered", "deferred", "in_progress", "missed", "failed"):
                rem.scheduled_at = new_utc
                rem.status = "scheduled"
                rem.retry_count = 0
                rem.last_error = None
                scheduled_rems.append(rem)
        if not scheduled_rems:
            new_rem = Reminder(task_id=task.id, scheduled_at=new_utc, status="scheduled")
            db.add(new_rem)
            scheduled_rems.append(new_rem)
        db.commit()

        scheduler = get_scheduler()
        job_ids: list[str] = []
        for rem in scheduled_rems:
            db.refresh(rem)
            job_id = scheduler.schedule_reminder(rem)
            if (scheduler._started or scheduler.scheduler.running) and scheduler.scheduler.get_job(job_id) is None:
                return {
                    "success": False,
                    "error": f"Database updated, but scheduler failed to register job {job_id}.",
                }
            job_ids.append(job_id)

        ist_str = to_ist(new_utc, tz_name).strftime("%Y-%m-%d %I:%M %p IST")
        log_audit(
            db,
            "task_rescheduled_voice",
            "voice_agent",
            {"task_id": task.id, "new_due_at_utc": new_utc.isoformat(), "ist": ist_str, "jobs": job_ids},
        )
        return {
            "success": True,
            "task_id": task.id,
            "title": task.title,
            "status": task.status,
            "scheduled_at_ist": ist_str,
            "scheduled_at_utc": new_utc.isoformat(),
            "reminder_id": scheduled_rems[0].id,
            "job_id": job_ids[0],
        }

    def complete_task(self, db: Session, task_id: int) -> dict:
        """Mark a task completed and cancel its pending scheduler jobs."""
        task = db.query(Task).filter(Task.id == task_id).first()
        if not task:
            return {"success": False, "error": f"Task #{task_id} not found."}
        task.status = "completed"
        scheduler = get_scheduler()
        for rem in task.reminders:
            if rem.status in ("scheduled", "triggered", "deferred", "in_progress"):
                rem.status = "completed"
                scheduler.cancel_reminder_job(rem.id)
        db.commit()
        log_audit(db, "task_completed_voice", "voice_agent", {"task_id": task.id})
        return {"success": True, "task_id": task.id, "title": task.title, "status": task.status}

    def cancel_task(self, db: Session, task_id: int) -> dict:
        """Mark a task cancelled and cancel its pending scheduler jobs."""
        task = db.query(Task).filter(Task.id == task_id).first()
        if not task:
            return {"success": False, "error": f"Task #{task_id} not found."}
        task.status = "cancelled"
        scheduler = get_scheduler()
        for rem in task.reminders:
            if rem.status in ("scheduled", "triggered", "deferred", "in_progress"):
                rem.status = "cancelled"
                scheduler.cancel_reminder_job(rem.id)
        db.commit()
        log_audit(db, "task_cancelled_voice", "voice_agent", {"task_id": task.id})
        return {"success": True, "task_id": task.id, "title": task.title, "status": task.status}

    def create_task(
        self,
        db: Session,
        title: str,
        due_date: str | None = None,
        due_time: str | None = None,
        description: str | None = None,
        timezone_name: str | None = None,
        language: str | None = None,
    ) -> dict:
        """Create a real task + reminder in DB and register it with APScheduler."""
        clean_title = (title or "").strip()
        if not clean_title:
            return {"success": False, "error": "Task title is required."}
        if not due_date or not str(due_date).strip():
            return {"success": False, "error": "due_date is required. Ask the user which date (e.g. today or tomorrow)."}
        if not due_time or not str(due_time).strip():
            return {"success": False, "error": "due_time is required. Ask the user what time they want the reminder."}

        pref = db.query(UserPreference).first()
        tz_name = (timezone_name or (pref.timezone if pref else None) or "Asia/Kolkata").strip() or "Asia/Kolkata"
        lang = (language or (pref.preferred_language if pref else None) or "tanglish").strip()

        ref_ist = now_ist(tz_name)
        raw_date = str(due_date).strip().lower()
        if raw_date in ("today", "inniku", "iniku", "indru"):
            resolved_date = ref_ist.strftime("%Y-%m-%d")
        elif raw_date in ("tomorrow", "naalaiku", "nalaiku", "nalai"):
            resolved_date = (ref_ist + timedelta(days=1)).strftime("%Y-%m-%d")
        else:
            resolved_date = str(due_date).strip()

        try:
            due_utc = parse_date_time_ist(resolved_date, str(due_time).strip(), tz_name, reference_ist=ref_ist, strict=True)
        except ValueError as exc:
            return {"success": False, "error": f"Invalid date or time: {exc}"}

        if due_utc is None:
            return {"success": False, "error": "Could not parse due_date and due_time."}
        if due_utc <= datetime.now(timezone.utc):
            return {
                "success": False,
                "error": "Scheduled time is in the past. Ask the user if they meant a later time or tomorrow.",
            }

        task = Task(
            title=clean_title,
            description=(description or "").strip() or None,
            raw_input=clean_title,
            language=lang,
            due_at=due_utc,
            timezone=tz_name,
            status="pending",
            priority="normal",
        )
        db.add(task)
        db.commit()
        db.refresh(task)

        rem = Reminder(task_id=task.id, scheduled_at=due_utc, status="scheduled")
        db.add(rem)
        db.commit()
        db.refresh(rem)

        scheduler = get_scheduler()
        job_id = scheduler.schedule_reminder(rem)
        if (scheduler._started or scheduler.scheduler.running) and scheduler.scheduler.get_job(job_id) is None:
            return {
                "success": False,
                "error": f"Task saved, but scheduler failed to register job {job_id}.",
            }

        ist_str = to_ist(due_utc, tz_name).strftime("%Y-%m-%d %I:%M %p IST")
        log_audit(
            db,
            "task_created_voice",
            "voice_agent",
            {"task_id": task.id, "title": task.title, "ist": ist_str, "job_id": job_id},
        )
        return {
            "success": True,
            "task_id": task.id,
            "title": task.title,
            "description": task.description,
            "status": task.status,
            "scheduled_at_ist": ist_str,
            "scheduled_at_utc": due_utc.isoformat(),
            "timezone": tz_name,
            "reminder_id": rem.id,
            "job_id": job_id,
        }

    def get_tasks(
        self,
        db: Session,
        filter_type: str = "upcoming",
        timezone_name: str | None = None,
    ) -> dict:
        """Retrieve actual tasks from DB filtered by today, tomorrow, upcoming, pending, or completed."""
        pref = db.query(UserPreference).first()
        tz_name = (timezone_name or (pref.timezone if pref else None) or "Asia/Kolkata").strip() or "Asia/Kolkata"
        now_utc = datetime.now(timezone.utc)
        today_ist = now_ist(tz_name).date()
        tomorrow_ist = today_ist + timedelta(days=1)
        f = (filter_type or "upcoming").strip().lower()

        rows = db.query(Task).order_by(Task.due_at.asc().nullslast(), Task.id.desc()).all()
        matched: list[dict] = []
        for t in rows:
            due_utc = t.due_at
            if due_utc is not None and due_utc.tzinfo is None:
                due_utc = due_utc.replace(tzinfo=timezone.utc)
            due_ist = to_ist(due_utc, tz_name) if due_utc is not None else None

            if f == "today":
                if t.status in ("completed", "cancelled") or due_ist is None or due_ist.date() != today_ist:
                    continue
            elif f == "tomorrow":
                if t.status in ("completed", "cancelled") or due_ist is None or due_ist.date() != tomorrow_ist:
                    continue
            elif f == "upcoming":
                if t.status not in ("pending", "postponed"):
                    continue
                if due_utc is not None and due_utc < now_utc:
                    continue
            elif f == "pending":
                if t.status not in ("pending", "postponed"):
                    continue
            elif f == "completed":
                if t.status != "completed":
                    continue
            elif f != "all":
                return {"success": False, "error": f"Unsupported filter_type '{filter_type}'. Use today, tomorrow, upcoming, pending, completed, or all."}

            matched.append(
                {
                    "task_id": t.id,
                    "title": t.title,
                    "description": t.description,
                    "status": t.status,
                    "scheduled_at_ist": due_ist.strftime("%Y-%m-%d %I:%M %p IST") if due_ist else None,
                    "timezone": t.timezone,
                }
            )

        return {"success": True, "filter": f, "count": len(matched), "tasks": matched}

    def delete_task(self, db: Session, task_id: int) -> dict:
        """Delete a task from DB and cancel any pending scheduler jobs."""
        task = db.query(Task).filter(Task.id == task_id).first()
        if not task:
            return {"success": False, "error": f"Task #{task_id} not found."}
        title = task.title
        scheduler = get_scheduler()
        for rem in task.reminders:
            scheduler.cancel_reminder_job(rem.id)
        db.delete(task)
        db.commit()
        log_audit(db, "task_deleted_voice", "voice_agent", {"task_id": task_id, "title": title})
        return {"success": True, "task_id": task_id, "title": title, "deleted": True}

    def handle_spoken_turn(
        self,
        db: Session,
        utterance: str,
        task_id: int | None = None,
        preferred_language: str | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> dict:
        """Process user speech, execute safe task updates, and return JARVIS reply."""
        pref = db.query(UserPreference).first()
        tz_name = pref.timezone if pref else "Asia/Kolkata"
        lang = preferred_language or (pref.preferred_language if pref else "tanglish")

        task = db.query(Task).filter(Task.id == task_id).first() if task_id else None
        decision: ConversationDecision = self.ai_brain.process_conversation_turn(
            user_utterance=utterance,
            active_task_title=task.title if task else None,
            preferred_language=lang,
            timezone_name=tz_name,
            conversation_history=history,
        )

        action_taken = None
        confirmation_id = None

        if decision.requires_confirmation:
            req = ConfirmationRequest(
                action_type=decision.confirmation_action_type or "external_commitment",
                title=decision.confirmation_summary or utterance[:200],
                details_json=json.dumps({"utterance": utterance, "task_id": task_id}),
                status="pending",
                requested_via="voice",
            )
            db.add(req)
            db.commit()
            db.refresh(req)
            confirmation_id = req.id
            action_taken = "confirmation_requested"
            log_audit(db, "confirmation_requested", "voice_agent", {"confirmation_id": req.id})

        elif task and decision.intent == "complete_task":
            self.complete_task(db, task.id)
            action_taken = "task_completed"

        elif task and decision.intent == "cancel_task":
            self.cancel_task(db, task.id)
            action_taken = "task_cancelled"

        elif task and decision.intent == "reschedule_task":
            res = self.reschedule_task(
                db,
                task_id=task.id,
                new_time_text=utterance if not (decision.reschedule_date_ist or decision.reschedule_time_ist or decision.reschedule_minutes) else None,
                new_date_ist=decision.reschedule_date_ist,
                new_time_ist=decision.reschedule_time_ist,
                minutes=decision.reschedule_minutes if not (decision.reschedule_date_ist or decision.reschedule_time_ist) else None,
            )
            if res.get("success"):
                action_taken = f"task_rescheduled:{res['scheduled_at_utc']}"
            else:
                action_taken = f"reschedule_failed:{res.get('error')}"
                decision.reply_text = f"Sorry, I could not reschedule: {res.get('error')}"

        return {
            "reply_text": decision.reply_text,
            "intent": decision.intent,
            "language": decision.language,
            "action_taken": action_taken,
            "requires_confirmation": decision.requires_confirmation,
            "confirmation_id": confirmation_id,
        }


def build_livekit_agent_instructions(user_name: str, language: str, task_title: str | None) -> str:
    """System instructions for the LiveKit real-time voice agent."""
    return (
        f"You are JARVIS, a warm, concise Indian personal AI calling assistant speaking with {user_name}. "
        f"Support natural Tamil, English, and Tanglish (preferred: {language}). "
        f"Current reminder topic: {task_title or 'General check-in'}. "
        "Listen carefully to interruptions, keep responses short for phone audio, "
        "and NEVER execute bookings, purchases, or payments without explicit verbal confirmation."
    )


async def run_livekit_worker_entrypoint(ctx) -> None:
    """LiveKit Agents worker entrypoint for real-time SIP/WebRTC voice rooms.

    Requires LIVEKIT_URL, LIVEKIT_API_KEY, LIVEKIT_API_SECRET and livekit-agents installed.
    """
    try:
        from livekit.agents import Agent, AgentSession
    except ImportError as exc:
        raise RuntimeError("livekit-agents is not installed. Run `pip install livekit-agents`.") from exc

    settings = get_settings()
    if not (settings.livekit_url and settings.livekit_api_key and settings.livekit_api_secret):
        raise RuntimeError("LiveKit credentials are missing in environment variables.")

    await ctx.connect()
    instructions = build_livekit_agent_instructions("User", settings.default_language, None)
    agent = Agent(instructions=instructions)
    session = AgentSession(allow_interruptions=True)
    await session.start(room=ctx.room, agent=agent)
    await session.generate_reply(
        instructions="Greet the user naturally in Tanglish and state the reminder."
    )
