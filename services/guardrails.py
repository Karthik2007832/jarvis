"""Consent, quiet-hours, call-frequency, and audit-logging guardrails."""

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from database.models import AuditLog, CallLog, UserPreference
from services.timezone_utils import (
    is_in_quiet_hours,
    next_allowed_time_after_quiet_hours,
    to_ist,
    to_utc,
)

CALL_ACTIVE_OR_ATTEMPTED_STATUSES = {
    "initiated",
    "ringing",
    "in_progress",
    "completed",
    "no_answer",
    "busy",
}


@dataclass
class CallPolicyDecision:
    """Outcome of pre-call safety and consent checks."""

    allowed: bool
    reason: str
    block_status: str | None = None
    defer_until_utc: datetime | None = None


def log_audit(db: Session, event_type: str, actor: str, details: dict) -> AuditLog:
    """Persist an audit log entry."""
    entry = AuditLog(
        event_type=event_type,
        actor=actor,
        details_json=json.dumps(details, default=str),
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry


def evaluate_call_policy(
    db: Session,
    pref: UserPreference,
    now_utc: datetime | None = None,
    is_manual_test: bool = False,
) -> CallPolicyDecision:
    """Enforce explicit call consent, quiet hours, daily cap, and cooldown."""
    now = now_utc or datetime.now(timezone.utc)

    if not pref.call_consent_enabled:
        return CallPolicyDecision(
            allowed=False,
            reason="Call blocked: No consent. Enable 'Outbound Call Consent' in Settings & Consent first.",
            block_status="blocked_no_consent",
        )

    if is_manual_test:
        return CallPolicyDecision(allowed=True, reason="Allowed (manual test call with consent)")

    if pref.quiet_hours_enabled and is_in_quiet_hours(
        now, pref.quiet_hours_start, pref.quiet_hours_end, pref.timezone
    ):
        defer_until = next_allowed_time_after_quiet_hours(
            now, pref.quiet_hours_start, pref.quiet_hours_end, pref.timezone
        )
        return CallPolicyDecision(
            allowed=False,
            reason=f"Blocked by quiet hours ({pref.quiet_hours_start}-{pref.quiet_hours_end} {pref.timezone}).",
            block_status="blocked_quiet_hours",
            defer_until_utc=defer_until,
        )

    # Count calls made today in user's local timezone
    local_now = to_ist(now, pref.timezone)
    local_midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
    day_start_utc = to_utc(local_midnight, pref.timezone)

    recent_calls = (
        db.query(CallLog)
        .filter(
            CallLog.created_at >= day_start_utc,
            CallLog.status.in_(CALL_ACTIVE_OR_ATTEMPTED_STATUSES),
        )
        .order_by(CallLog.created_at.desc())
        .all()
    )

    if len(recent_calls) >= pref.max_calls_per_day:
        return CallPolicyDecision(
            allowed=False,
            reason=f"Daily call limit reached ({pref.max_calls_per_day} calls/day).",
            block_status="blocked_frequency_limit",
            defer_until_utc=day_start_utc + timedelta(days=1),
        )

    if recent_calls and pref.min_call_interval_minutes > 0:
        last_call = recent_calls[0]
        last_ts = last_call.created_at
        if last_ts.tzinfo is None:
            last_ts = last_ts.replace(tzinfo=timezone.utc)
        cooldown_until = last_ts + timedelta(minutes=pref.min_call_interval_minutes)
        if now < cooldown_until:
            return CallPolicyDecision(
                allowed=False,
                reason=f"Minimum call interval ({pref.min_call_interval_minutes} min) not elapsed.",
                block_status="blocked_frequency_limit",
                defer_until_utc=cooldown_until,
            )

    return CallPolicyDecision(allowed=True, reason="Allowed")
