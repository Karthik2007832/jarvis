"""Permission-controlled Calendar, Email, and Confirmation-Gated Tool Integrations."""

import json
import logging
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage

from sqlalchemy.orm import Session

from backend.config import get_settings
from database.models import ConfirmationRequest, UserPreference
from services.guardrails import log_audit

logger = logging.getLogger(__name__)


def execute_approved_confirmation(db: Session, req: ConfirmationRequest) -> dict:
    """Execute a confirmation request ONLY after explicit user approval."""
    if req.status != "approved":
        return {"executed": False, "error": f"Cannot execute request in status '{req.status}'."}

    settings = get_settings()
    pref = db.query(UserPreference).first()
    details = json.loads(req.details_json or "{}")

    if req.action_type == "email_send":
        if not (pref and pref.email_enabled and settings.email_integration_enabled):
            req.status = "failed"
            req.execution_result = "Email integration is disabled in settings/environment."
            db.commit()
            return {"executed": False, "error": req.execution_result}
        try:
            _send_smtp_email(
                to_email=details.get("to_email", ""),
                subject=details.get("subject", req.title),
                body=details.get("body", req.title),
            )
            req.status = "executed"
            req.execution_result = "Email sent via SMTP."
            req.resolved_at = datetime.now(timezone.utc)
            db.commit()
            log_audit(db, "email_sent", "tools", {"confirmation_id": req.id})
            return {"executed": True, "result": req.execution_result}
        except Exception as exc:
            req.status = "failed"
            req.execution_result = str(exc)
            db.commit()
            return {"executed": False, "error": str(exc)}

    if req.action_type == "calendar_event":
        if not (pref and pref.calendar_enabled and settings.calendar_integration_enabled):
            req.status = "failed"
            req.execution_result = "Calendar integration is disabled in settings/environment."
            db.commit()
            return {"executed": False, "error": req.execution_result}
        req.status = "executed"
        req.execution_result = "Calendar event recorded (connect Google Calendar OAuth credentials for live sync)."
        req.resolved_at = datetime.now(timezone.utc)
        db.commit()
        log_audit(db, "calendar_event_created", "tools", {"confirmation_id": req.id})
        return {"executed": True, "result": req.execution_result}

    # For bookings, purchases, payments, external commitments:
    # Never fabricate a real external booking or payment.
    req.status = "executed"
    req.execution_result = (
        f"Confirmed by user for '{req.action_type}'. Ready for external provider execution "
        "(no external payment/booking API connected)."
    )
    req.resolved_at = datetime.now(timezone.utc)
    db.commit()
    log_audit(db, "confirmation_executed", "tools", {"confirmation_id": req.id, "action_type": req.action_type})
    return {"executed": True, "result": req.execution_result}


def _send_smtp_email(to_email: str, subject: str, body: str) -> None:
    """Send an email using configured SMTP credentials."""
    settings = get_settings()
    if not (settings.smtp_host and settings.smtp_username and settings.smtp_password and to_email):
        raise ValueError("SMTP configuration or recipient email is incomplete.")

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.smtp_from_email or settings.smtp_username
    msg["To"] = to_email
    msg.set_content(body)

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
        server.starttls()
        server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(msg)
