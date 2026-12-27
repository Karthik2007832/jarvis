"""Call history, reminder trigger, voice turn simulation, and Exotel webhooks."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Form, HTTPException, Response
from sqlalchemy.orm import Session

from backend.auth import require_auth
from backend.config import get_settings
from backend.schemas import CallLogResponse, SimulateTurnRequest
from database.models import CallLog, Reminder, UserPreference
from database.session import get_db
from integrations.agentring import check_agentring_readiness, place_agentring_call
from services.guardrails import evaluate_call_policy
from services.scheduler import get_scheduler
from services.voice_agent import VoiceSessionHandler

router = APIRouter(tags=["calls"])


@router.get("/api/calls", response_model=list[CallLogResponse], dependencies=[Depends(require_auth)])
def list_call_logs(limit: int = 50, db: Session = Depends(get_db)):
    return (
        db.query(CallLog)
        .order_by(CallLog.created_at.desc())
        .limit(min(limit, 200))
        .all()
    )


@router.get("/api/calls/agentring-status", dependencies=[Depends(require_auth)])
def get_agentring_status():
    """Return live readiness diagnostics for AgentRing relay, daemon, pairing, and Gemini key."""
    return check_agentring_readiness().to_dict()


@router.post("/api/calls/test", dependencies=[Depends(require_auth)])
def trigger_agentring_test_call(db: Session = Depends(get_db)):
    """Initiate a real AgentRing test call to the user's paired Android phone."""
    pref = db.query(UserPreference).first()
    if not pref:
        raise HTTPException(status_code=404, detail="User preferences not initialized")

    decision = evaluate_call_policy(db, pref, is_manual_test=True)
    if not decision.allowed:
        call_log = CallLog(
            provider="agentring",
            to_number=pref.phone_number,
            from_number="AGENTRING",
            direction="outbound",
            status=decision.block_status or "blocked_no_consent",
            language_used=pref.preferred_language,
            error_message=decision.reason,
        )
        db.add(call_log)
        db.commit()
        return {
            "success": False,
            "status": decision.block_status or "blocked_no_consent",
            "error": decision.reason,
            "call_log_id": call_log.id,
        }

    return place_agentring_call(
        db=db,
        message="Hello! This is Jarvis. This is a test call.",
        pref=pref,
    )


@router.post("/api/calls/trigger/{reminder_id}", dependencies=[Depends(require_auth)])
def trigger_reminder_call(reminder_id: int, db: Session = Depends(get_db)):
    rem = db.query(Reminder).filter(Reminder.id == reminder_id).first()
    if not rem:
        raise HTTPException(status_code=404, detail="Reminder not found")
    return get_scheduler().process_reminder(reminder_id, is_manual=True)


@router.post("/api/calls/simulate-turn", dependencies=[Depends(require_auth)])
def simulate_voice_turn(payload: SimulateTurnRequest, db: Session = Depends(get_db)):
    """Simulate a two-way voice turn (Tamil / English / Tanglish) for local testing."""
    handler = VoiceSessionHandler()
    return handler.handle_spoken_turn(
        db=db,
        utterance=payload.utterance,
        task_id=payload.task_id,
        preferred_language=payload.language,
    )


@router.post("/api/webhooks/exotel/status")
def exotel_status_callback(
    CallSid: str = Form(...),
    Status: str = Form(...),
    ConversationDuration: int = Form(0),
    RecordingUrl: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Official Exotel terminal status callback handler."""
    call_log = db.query(CallLog).filter(CallLog.external_call_sid == CallSid).first()
    if not call_log:
        return {"received": True, "matched": False}

    mapped_status = {
        "completed": "completed",
        "no-answer": "no_answer",
        "busy": "busy",
        "failed": "failed",
        "canceled": "failed",
    }.get(Status.lower(), Status.lower())

    call_log.status = mapped_status
    call_log.duration_seconds = ConversationDuration
    call_log.ended_at = datetime.now(timezone.utc)
    if RecordingUrl:
        call_log.transcript_summary = (
            (call_log.transcript_summary or "") + f"\nRecording: {RecordingUrl}"
        ).strip()
    db.commit()
    return {"received": True, "matched": True, "status": mapped_status}


@router.api_route("/api/webhooks/exotel/exoml", methods=["GET", "POST"])
def exotel_exoml_response():
    """Return valid ExoML XML for Exotel Voicebot / SIP bridge."""
    settings = get_settings()
    ws_url = settings.livekit_url or "wss://your-livekit-sip-or-voicebot-endpoint"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<Response>"
        "<Say>Vanakkam, this is JARVIS, your personal assistant.</Say>"
        f"<Stream url=\"{ws_url}\" />"
        "</Response>"
    )
    return Response(content=xml, media_type="application/xml")
