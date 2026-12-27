"""Exotel (India) and Mock telephony providers for outbound mobile calls."""

import logging
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone

import httpx
from sqlalchemy.orm import Session

from backend.config import get_settings
from database.models import CallLog, Reminder, Task, UserPreference
from services.guardrails import log_audit

logger = logging.getLogger(__name__)


class TelephonyProvider(ABC):
    """Abstract telephony provider interface."""

    name: str

    @abstractmethod
    def place_outbound_call(
        self, db: Session, reminder: Reminder, task: Task, pref: UserPreference
    ) -> CallLog:
        """Initiate an outbound call and persist a CallLog."""


class MockTelephonyProvider(TelephonyProvider):
    """Local development telephony simulator. Does NOT place real mobile calls."""

    name = "mock"

    def place_outbound_call(
        self, db: Session, reminder: Reminder, task: Task, pref: UserPreference
    ) -> CallLog:
        now = datetime.now(timezone.utc)
        sid = f"MOCK_{uuid.uuid4().hex[:12].upper()}"
        call_log = CallLog(
            reminder_id=reminder.id,
            task_id=task.id,
            provider="mock",
            external_call_sid=sid,
            to_number=pref.phone_number,
            from_number="JARVIS-MOCK",
            direction="outbound",
            status="completed",
            duration_seconds=18,
            language_used=pref.preferred_language,
            transcript_summary=f"[MOCK CALL] Reminded user about: {task.title}",
            started_at=now,
            ended_at=now,
        )
        db.add(call_log)
        db.commit()
        db.refresh(call_log)
        log_audit(
            db,
            "mock_call_placed",
            "telephony",
            {"call_log_id": call_log.id, "sid": sid, "task_id": task.id},
        )
        return call_log


class ExotelTelephonyProvider(TelephonyProvider):
    """Official Exotel v1 REST API client for outbound calls in India.

    Docs: https://developer.exotel.com/api/#call-a-customer-connect-to-a-flow
    """

    name = "exotel"

    def __init__(self):
        self.settings = get_settings()

    def is_configured(self) -> bool:
        s = self.settings
        return all(
            [
                s.exotel_api_key,
                s.exotel_api_token,
                s.exotel_account_sid,
                s.exotel_caller_id,
                s.exotel_app_id,
            ]
        )

    def place_outbound_call(
        self, db: Session, reminder: Reminder, task: Task, pref: UserPreference
    ) -> CallLog:
        s = self.settings
        now = datetime.now(timezone.utc)

        if not self.is_configured():
            call_log = CallLog(
                reminder_id=reminder.id,
                task_id=task.id,
                provider="exotel",
                to_number=pref.phone_number,
                from_number=s.exotel_caller_id,
                direction="outbound",
                status="failed",
                language_used=pref.preferred_language,
                error_message="Exotel credentials or ExoML App ID are not configured.",
                started_at=now,
            )
            db.add(call_log)
            db.commit()
            db.refresh(call_log)
            return call_log

        url = f"https://{s.exotel_subdomain}/v1/Accounts/{s.exotel_account_sid}/Calls/connect.json"
        exoml_url = f"http://my.exotel.com/{s.exotel_account_sid}/exoml/start_voice/{s.exotel_app_id}"
        status_callback = f"{s.public_base_url.rstrip('/')}/api/webhooks/exotel/status"

        payload = {
            "From": pref.phone_number,
            "CallerId": s.exotel_caller_id,
            "Url": exoml_url,
            "StatusCallback": status_callback,
            "StatusCallbackEvents[0]": "terminal",
            "CustomField": f"reminder:{reminder.id}|task:{task.id}",
        }

        try:
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(
                    url,
                    data=payload,
                    auth=(s.exotel_api_key, s.exotel_api_token),
                )
                resp.raise_for_status()
                body = resp.json()
                call_data = body.get("Call", {})
                sid = call_data.get("Sid")
                call_log = CallLog(
                    reminder_id=reminder.id,
                    task_id=task.id,
                    provider="exotel",
                    external_call_sid=sid,
                    to_number=pref.phone_number,
                    from_number=s.exotel_caller_id,
                    direction="outbound",
                    status="initiated",
                    language_used=pref.preferred_language,
                    started_at=now,
                )
        except Exception as exc:
            logger.error("Exotel outbound call failed: %s", exc)
            call_log = CallLog(
                reminder_id=reminder.id,
                task_id=task.id,
                provider="exotel",
                to_number=pref.phone_number,
                from_number=s.exotel_caller_id,
                direction="outbound",
                status="failed",
                language_used=pref.preferred_language,
                error_message=str(exc),
                started_at=now,
            )

        db.add(call_log)
        db.commit()
        db.refresh(call_log)
        log_audit(
            db,
            "exotel_call_attempt",
            "telephony",
            {"call_log_id": call_log.id, "status": call_log.status, "sid": call_log.external_call_sid},
        )
        return call_log


class AgentRingTelephonyProvider(TelephonyProvider):
    """Open-source AgentRing VoIP/FCM calling provider."""

    name = "agentring"

    def place_outbound_call(
        self, db: Session, reminder: Reminder, task: Task, pref: UserPreference
    ) -> CallLog:
        from integrations.agentring import place_agentring_call

        result = place_agentring_call(
            db=db,
            message=f"Hello! This is Jarvis. Reminder: {task.title}",
            pref=pref,
            task_id=task.id,
            reminder_id=reminder.id,
        )
        return db.query(CallLog).filter(CallLog.id == result["call_log_id"]).first()


def get_telephony_provider() -> TelephonyProvider:
    """Return configured telephony provider (agentring or mock for unit tests)."""
    settings = get_settings()
    if settings.telephony_provider.lower() == "mock":
        return MockTelephonyProvider()
    return AgentRingTelephonyProvider()


def dispatch_reminder_call(
    db: Session, reminder: Reminder, task: Task, pref: UserPreference
) -> CallLog:
    """Dispatcher function registered with ReminderSchedulerService."""
    provider = get_telephony_provider()
    return provider.place_outbound_call(db, reminder, task, pref)
