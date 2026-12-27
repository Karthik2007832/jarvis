"""Settings, consent, confirmation gates, audit logs, and agent status endpoints."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.auth import require_auth
from backend.config import get_settings
from backend.schemas import (
    ConfirmationResponse,
    UserPreferenceResponse,
    UserPreferenceUpdate,
)
from database.models import AuditLog, ConfirmationRequest, Reminder, Task, UserPreference
from database.session import get_db
from integrations.agentring import check_agentring_readiness
from integrations.stt_tts import get_stt_provider, get_tts_provider
from integrations.tools import execute_approved_confirmation
from services.ai_brain import AIBrain
from services.guardrails import log_audit
from services.scheduler import get_scheduler

router = APIRouter(tags=["settings"], dependencies=[Depends(require_auth)])


@router.get("/api/settings", response_model=UserPreferenceResponse)
def get_preferences(db: Session = Depends(get_db)):
    pref = db.query(UserPreference).first()
    if not pref:
        raise HTTPException(status_code=404, detail="Preferences not initialized")
    return pref


@router.put("/api/settings", response_model=UserPreferenceResponse)
def update_preferences(payload: UserPreferenceUpdate, db: Session = Depends(get_db)):
    pref = db.query(UserPreference).first()
    if not pref:
        raise HTTPException(status_code=404, detail="Preferences not initialized")

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(pref, field, value)
    db.commit()
    db.refresh(pref)
    log_audit(db, "preferences_updated", "user", payload.model_dump(exclude_unset=True))
    return pref


@router.get("/api/confirmations", response_model=list[ConfirmationResponse])
def list_confirmations(db: Session = Depends(get_db)):
    return (
        db.query(ConfirmationRequest)
        .order_by(ConfirmationRequest.created_at.desc())
        .limit(50)
        .all()
    )


@router.post("/api/confirmations/{confirmation_id}/approve")
def approve_confirmation(confirmation_id: int, db: Session = Depends(get_db)):
    req = db.query(ConfirmationRequest).filter(ConfirmationRequest.id == confirmation_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Confirmation request not found")
    if req.status != "pending":
        raise HTTPException(status_code=400, detail=f"Request already {req.status}")

    req.status = "approved"
    req.resolved_at = datetime.now(timezone.utc)
    db.commit()
    result = execute_approved_confirmation(db, req)
    db.refresh(req)
    return {"confirmation": ConfirmationResponse.model_validate(req), "execution": result}


@router.post("/api/confirmations/{confirmation_id}/reject", response_model=ConfirmationResponse)
def reject_confirmation(confirmation_id: int, db: Session = Depends(get_db)):
    req = db.query(ConfirmationRequest).filter(ConfirmationRequest.id == confirmation_id).first()
    if not req:
        raise HTTPException(status_code=404, detail="Confirmation request not found")
    req.status = "rejected"
    req.resolved_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(req)
    log_audit(db, "confirmation_rejected", "user", {"confirmation_id": req.id})
    return req


@router.get("/api/status")
def get_agent_status(db: Session = Depends(get_db)):
    settings = get_settings()
    pref = db.query(UserPreference).first()
    stt = get_stt_provider(pref.stt_provider if pref else None).get_config()
    tts = get_tts_provider(pref.tts_provider if pref else None).get_config()
    agentring_ready = check_agentring_readiness().ready if settings.telephony_provider == "agentring" else False
    brain = AIBrain()

    pending_tasks = db.query(Task).filter(Task.status.in_(["pending", "postponed"])).count()
    scheduled_reminders = db.query(Reminder).filter(Reminder.status == "scheduled").count()
    pending_confirmations = db.query(ConfirmationRequest).filter(ConfirmationRequest.status == "pending").count()

    return {
        "app_name": settings.app_name,
        "environment": settings.app_env,
        "timezone": pref.timezone if pref else settings.default_timezone,
        "scheduler_running": get_scheduler().scheduler.running,
        "llm_provider": "groq",
        "llm_model": settings.groq_model,
        "llm_configured": brain.is_llm_configured,
        "telephony_provider": settings.telephony_provider,
        "agentring_ready": agentring_ready,
        "livekit_configured": bool(settings.livekit_url and settings.livekit_api_key),
        "stt": {"provider": stt.provider, "configured": stt.configured, "languages": stt.language_codes},
        "tts": {"provider": tts.provider, "configured": tts.configured, "language": tts.language},
        "call_consent_enabled": pref.call_consent_enabled if pref else False,
        "counts": {
            "pending_tasks": pending_tasks,
            "scheduled_reminders": scheduled_reminders,
            "pending_confirmations": pending_confirmations,
        },
    }


@router.get("/api/audit-logs")
def get_audit_logs(limit: int = 50, db: Session = Depends(get_db)):
    logs = db.query(AuditLog).order_by(AuditLog.created_at.desc()).limit(min(limit, 200)).all()
    return [
        {
            "id": l.id,
            "event_type": l.event_type,
            "actor": l.actor,
            "details_json": l.details_json,
            "created_at": l.created_at,
        }
        for l in logs
    ]
