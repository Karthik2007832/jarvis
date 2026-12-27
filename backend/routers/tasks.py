"""Task & reminder CRUD + natural-language task creation endpoints."""

import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.auth import require_auth
from backend.schemas import (
    NaturalLanguageTaskRequest,
    NaturalLanguageTaskResponse,
    TaskCreateRequest,
    TaskPostponeRequest,
    TaskResponse,
    TaskUpdateRequest,
)
from database.models import ConfirmationRequest, Reminder, Task, UserPreference
from database.session import get_db
from services.ai_brain import AIBrain
from services.guardrails import log_audit
from services.scheduler import get_scheduler
from services.timezone_utils import now_ist, parse_date_time_ist, to_utc

router = APIRouter(prefix="/api/tasks", tags=["tasks"], dependencies=[Depends(require_auth)])


def _create_reminder_for_task(db: Session, task: Task, scheduled_at: datetime) -> Reminder:
    rem = Reminder(
        task_id=task.id,
        scheduled_at=to_utc(scheduled_at, task.timezone),
        status="scheduled",
    )
    db.add(rem)
    db.commit()
    db.refresh(rem)
    get_scheduler().schedule_reminder(rem)
    return rem


@router.get("", response_model=list[TaskResponse])
def list_tasks(status_filter: str | None = None, db: Session = Depends(get_db)):
    query = db.query(Task)
    if status_filter:
        query = query.filter(Task.status == status_filter)
    return query.order_by(Task.created_at.desc()).all()


@router.post("/nl", response_model=NaturalLanguageTaskResponse, status_code=status.HTTP_201_CREATED)
def create_task_from_natural_language(
    payload: NaturalLanguageTaskRequest,
    db: Session = Depends(get_db),
):
    pref = db.query(UserPreference).first()
    tz_name = pref.timezone if pref else "Asia/Kolkata"

    brain = AIBrain()
    extracted = brain.extract_task(payload.text, timezone_name=tz_name)
    if payload.due_date or payload.due_time:
        date_str = (payload.due_date or "").strip() or now_ist(tz_name).strftime("%Y-%m-%d")
        time_str = (payload.due_time or "").strip() or "09:00"
        try:
            due_utc = parse_date_time_ist(date_str, time_str, tz_name, strict=True)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid due date or time: {exc}",
            ) from exc
    elif payload.scheduled_at:
        due_utc = to_utc(payload.scheduled_at, tz_name)
    else:
        due_utc = extracted.due_at_utc

    task = Task(
        title=extracted.title,
        description=extracted.description,
        raw_input=payload.text,
        language=extracted.language,
        due_at=due_utc,
        timezone=tz_name,
        status="pending",
        priority=extracted.priority,
    )
    db.add(task)
    db.commit()
    db.refresh(task)

    if payload.create_reminder and due_utc:
        _create_reminder_for_task(db, task, due_utc)
        db.refresh(task)

    confirmation_id = None
    if extracted.requires_confirmation:
        conf = ConfirmationRequest(
            action_type=extracted.confirmation_action_type or "external_commitment",
            title=extracted.title,
            details_json=json.dumps({"raw_input": payload.text, "task_id": task.id}),
            status="pending",
            requested_via="api",
        )
        db.add(conf)
        db.commit()
        db.refresh(conf)
        confirmation_id = conf.id

    log_audit(db, "task_created_nl", "user", {"task_id": task.id, "language": extracted.language})
    return NaturalLanguageTaskResponse(
        task=TaskResponse.model_validate(task),
        extracted_language=extracted.language,
        requires_confirmation=extracted.requires_confirmation,
        confirmation_id=confirmation_id,
    )


@router.post("", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
def create_task(payload: TaskCreateRequest, db: Session = Depends(get_db)):
    due_utc = to_utc(payload.due_at, payload.timezone) if payload.due_at else None
    task = Task(
        title=payload.title,
        description=payload.description,
        language=payload.language,
        due_at=due_utc,
        timezone=payload.timezone,
        status="pending",
        priority=payload.priority,
    )
    db.add(task)
    db.commit()
    db.refresh(task)

    if payload.create_reminder and due_utc:
        _create_reminder_for_task(db, task, due_utc)
        db.refresh(task)

    return task


@router.patch("/{task_id}", response_model=TaskResponse)
def update_task(task_id: int, payload: TaskUpdateRequest, db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    if payload.title is not None:
        task.title = payload.title
    if payload.description is not None:
        task.description = payload.description
    if payload.priority is not None:
        task.priority = payload.priority
    if payload.status is not None:
        task.status = payload.status
    if payload.due_at is not None:
        due_utc = to_utc(payload.due_at, task.timezone)
        task.due_at = due_utc
        for rem in task.reminders:
            if rem.status in ("scheduled", "deferred"):
                rem.scheduled_at = due_utc
                get_scheduler().schedule_reminder(rem)

    db.commit()
    db.refresh(task)
    return task


@router.post("/{task_id}/postpone", response_model=TaskResponse)
def postpone_task(task_id: int, payload: TaskPostponeRequest, db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    base_dt = task.due_at or datetime.now(timezone.utc)
    if base_dt.tzinfo is None:
        base_dt = base_dt.replace(tzinfo=timezone.utc)
    new_due = max(base_dt, datetime.now(timezone.utc)) + timedelta(minutes=payload.minutes)

    task.due_at = new_due
    task.status = "postponed"
    if task.reminders:
        for rem in task.reminders:
            if rem.status in ("scheduled", "deferred", "triggered", "failed"):
                rem.scheduled_at = new_due
                rem.status = "scheduled"
                rem.retry_count = 0
                get_scheduler().schedule_reminder(rem)
    else:
        _create_reminder_for_task(db, task, new_due)

    db.commit()
    db.refresh(task)
    return task


@router.post("/{task_id}/complete", response_model=TaskResponse)
def complete_task(task_id: int, db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    task.status = "completed"
    for rem in task.reminders:
        rem.status = "completed"
        get_scheduler().cancel_reminder_job(rem.id)

    db.commit()
    db.refresh(task)
    return task


@router.delete("/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(task_id: int, db: Session = Depends(get_db)):
    task = db.query(Task).filter(Task.id == task_id).first()
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")

    for rem in task.reminders:
        get_scheduler().cancel_reminder_job(rem.id)

    db.delete(task)
    db.commit()
    return None
