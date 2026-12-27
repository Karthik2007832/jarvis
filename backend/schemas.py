"""Pydantic v2 request and response schemas."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class NaturalLanguageTaskRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=1000)
    due_date: Optional[str] = None
    due_time: Optional[str] = None
    scheduled_at: Optional[datetime] = None
    create_reminder: bool = True


class TaskCreateRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = None
    due_at: Optional[datetime] = None
    timezone: str = "Asia/Kolkata"
    language: str = "tanglish"
    priority: str = "normal"
    create_reminder: bool = True


class TaskUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=255)
    description: Optional[str] = None
    due_at: Optional[datetime] = None
    priority: Optional[str] = None
    status: Optional[str] = None


class TaskPostponeRequest(BaseModel):
    minutes: int = Field(default=30, ge=1, le=10080)


class ReminderResponse(BaseModel):
    id: int
    task_id: int
    scheduled_at: datetime
    status: str
    retry_count: int
    max_retries: int
    last_error: Optional[str] = None

    model_config = {"from_attributes": True}


class TaskResponse(BaseModel):
    id: int
    title: str
    description: Optional[str] = None
    raw_input: Optional[str] = None
    language: str
    due_at: Optional[datetime] = None
    timezone: str
    status: str
    priority: str
    created_at: datetime
    updated_at: datetime
    reminders: list[ReminderResponse] = []

    model_config = {"from_attributes": True}


class NaturalLanguageTaskResponse(BaseModel):
    task: TaskResponse
    extracted_language: str
    requires_confirmation: bool
    confirmation_id: Optional[int] = None


class CallLogResponse(BaseModel):
    id: int
    reminder_id: Optional[int] = None
    task_id: Optional[int] = None
    provider: str
    external_call_sid: Optional[str] = None
    to_number: str
    from_number: Optional[str] = None
    direction: str
    status: str
    duration_seconds: int
    language_used: str
    transcript_summary: Optional[str] = None
    error_message: Optional[str] = None
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    created_at: datetime

    model_config = {"from_attributes": True}


class UserPreferenceResponse(BaseModel):
    user_name: str
    phone_number: str
    preferred_language: str
    timezone: str
    call_consent_enabled: bool
    quiet_hours_enabled: bool
    quiet_hours_start: str
    quiet_hours_end: str
    max_calls_per_day: int
    min_call_interval_minutes: int
    stt_provider: str
    tts_provider: str
    calendar_enabled: bool
    email_enabled: bool

    model_config = {"from_attributes": True}


class UserPreferenceUpdate(BaseModel):
    user_name: Optional[str] = None
    phone_number: Optional[str] = None
    preferred_language: Optional[str] = None
    timezone: Optional[str] = None
    call_consent_enabled: Optional[bool] = None
    quiet_hours_enabled: Optional[bool] = None
    quiet_hours_start: Optional[str] = None
    quiet_hours_end: Optional[str] = None
    max_calls_per_day: Optional[int] = Field(default=None, ge=1, le=50)
    min_call_interval_minutes: Optional[int] = Field(default=None, ge=0, le=1440)
    stt_provider: Optional[str] = None
    tts_provider: Optional[str] = None
    calendar_enabled: Optional[bool] = None
    email_enabled: Optional[bool] = None


class ConfirmationResponse(BaseModel):
    id: int
    action_type: str
    title: str
    details_json: str
    status: str
    requested_via: str
    execution_result: Optional[str] = None
    created_at: datetime
    resolved_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class SimulateTurnRequest(BaseModel):
    utterance: str = Field(..., min_length=1, max_length=1000)
    task_id: Optional[int] = None
    language: Optional[str] = None
