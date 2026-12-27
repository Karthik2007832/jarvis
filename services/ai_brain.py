"""Groq-powered AI brain for Tamil, English, and Tanglish NLU & voice dialogue."""

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any

from groq import Groq
from pydantic import BaseModel, Field

from backend.config import get_settings
from services.timezone_utils import now_ist, parse_date_time_ist, to_ist, to_utc

logger = logging.getLogger(__name__)

SENSITIVE_KEYWORDS = (
    "book",
    "booking",
    "reserve",
    "buy",
    "purchase",
    "pay",
    "payment",
    "transfer",
    "order",
    "ticket",
    "flight",
    "hotel",
    "commit",
    "confirm",
)

TAMIL_UNICODE_RE = re.compile(r"[\u0B80-\u0BFF]")
TANGLISH_MARKERS = (
    "naalaiku",
    "nalaiku",
    "innaiku",
    "iniku",
    "kalaila",
    "kaalaila",
    "saayangaalam",
    "nightu",
    "manikku",
    "maniku",
    "pannu",
    "panna",
    "sollu",
    "remind",
    "ku",
    "la",
)


class ExtractedTask(BaseModel):
    """Structured task extracted from natural language."""

    title: str
    description: str | None = None
    date_ist: str | None = None  # YYYY-MM-DD
    time_ist: str | None = None  # HH:MM (24h)
    due_at_utc: datetime | None = None
    timezone: str = "Asia/Kolkata"
    language: str = "tanglish"
    priority: str = "normal"
    requires_confirmation: bool = False
    confirmation_action_type: str | None = None
    confidence: float = 0.85


class ConversationDecision(BaseModel):
    """Structured decision from a spoken or text conversational turn."""

    reply_text: str
    language: str = "tanglish"
    intent: str = Field(
        default="chat",
        description="One of: chat, complete_task, reschedule_task, cancel_task, create_task, request_confirmation, end_call",
    )
    reschedule_date_ist: str | None = None
    reschedule_time_ist: str | None = None
    reschedule_minutes: int | None = None
    new_task_title: str | None = None
    requires_confirmation: bool = False
    confirmation_action_type: str | None = None
    confirmation_summary: str | None = None


def detect_language_heuristic(text: str) -> str:
    """Detect whether text is Tamil script, Tanglish, or English."""
    if TAMIL_UNICODE_RE.search(text):
        return "tamil"
    lowered = text.lower()
    if any(re.search(rf"\b{m}\b", lowered) for m in TANGLISH_MARKERS):
        return "tanglish"
    return "english"


def _detect_sensitive_action(text: str) -> str | None:
    lowered = text.lower()
    if any(k in lowered for k in ("pay", "payment", "transfer", "upi")):
        return "payment"
    if any(k in lowered for k in ("buy", "purchase", "order")):
        return "purchase"
    if any(k in lowered for k in ("book", "booking", "reserve", "ticket", "flight", "hotel")):
        return "booking"
    if any(k in lowered for k in ("commit", "rsvp", "appointment confirm")):
        return "external_commitment"
    return None


class AIBrain:
    """Handles Groq LLM calls with deterministic fallback when API key is absent."""

    def __init__(self, api_key: str | None = None, model: str | None = None):
        settings = get_settings()
        self.api_key = api_key if api_key is not None else settings.groq_api_key
        self.model = model or settings.groq_model
        self.temperature = settings.groq_temperature
        self._client = Groq(api_key=self.api_key) if self.api_key else None

    @property
    def is_llm_configured(self) -> bool:
        return self._client is not None

    def extract_task(
        self, text: str, timezone_name: str = "Asia/Kolkata", reference_ist: datetime | None = None
    ) -> ExtractedTask:
        """Extract structured task details from Tamil, English, or Tanglish input."""
        ref = reference_ist or now_ist(timezone_name)
        if self._client:
            try:
                return self._extract_task_via_groq(text, timezone_name, ref)
            except Exception as exc:
                logger.warning("Groq task extraction failed, using fallback parser: %s", exc)
        return self._extract_task_fallback(text, timezone_name, ref)

    def _extract_task_via_groq(
        self, text: str, timezone_name: str, ref_ist: datetime
    ) -> ExtractedTask:
        system_prompt = (
            "You are JARVIS, a personal AI assistant for a user in India. "
            "Extract a structured task from the user's message in Tamil, English, or Tanglish (mixed Tamil-English). "
            f"Current local date/time in {timezone_name}: {ref_ist.strftime('%Y-%m-%d %H:%M %A')}. "
            "Return ONLY valid JSON with keys: "
            "title (string, concise English/Tanglish task title), "
            "description (string or null), "
            "date_ist (YYYY-MM-DD or null), "
            "time_ist (HH:MM 24-hour or null), "
            "language ('tamil' | 'english' | 'tanglish'), "
            "priority ('low' | 'normal' | 'high'), "
            "requires_confirmation (boolean, true ONLY for bookings, purchases, payments, or external commitments), "
            "confirmation_action_type ('booking' | 'purchase' | 'payment' | 'external_commitment' | null)."
        )
        completion = self._client.chat.completions.create(
            model=self.model,
            temperature=self.temperature,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": text},
            ],
        )
        raw = completion.choices[0].message.content or "{}"
        data = json.loads(raw)
        due_utc = parse_date_time_ist(
            data.get("date_ist"), data.get("time_ist"), timezone_name, ref_ist
        )
        return ExtractedTask(
            title=data.get("title") or text[:100],
            description=data.get("description"),
            date_ist=data.get("date_ist"),
            time_ist=data.get("time_ist"),
            due_at_utc=due_utc,
            timezone=timezone_name,
            language=data.get("language") or detect_language_heuristic(text),
            priority=data.get("priority") or "normal",
            requires_confirmation=bool(data.get("requires_confirmation", False)),
            confirmation_action_type=data.get("confirmation_action_type"),
        )

    def _extract_task_fallback(
        self, text: str, timezone_name: str, ref_ist: datetime
    ) -> ExtractedTask:
        """Deterministic fallback parser for Tamil/English/Tanglish when Groq key is absent."""
        lowered = text.lower()
        lang = detect_language_heuristic(text)

        target_date = ref_ist.date()
        if any(w in lowered for w in ("tomorrow", "naalaiku", "nalaiku", "நாளை", "நாளைக்கு")):
            target_date = target_date + timedelta(days=1)
        elif any(w in lowered for w in ("day after tomorrow", "naalanniku")):
            target_date = target_date + timedelta(days=2)

        date_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", lowered)
        if date_match:
            target_date = datetime.strptime(date_match.group(1), "%Y-%m-%d").date()

        time_ist: str | None = None
        # Match "9:30 am", "9 am", "18:00", "9 மணிக்கு"
        t_match = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", lowered)
        if t_match:
            hour = int(t_match.group(1))
            minute = int(t_match.group(2) or 0)
            ampm = t_match.group(3)
            if ampm == "pm" and hour != 12:
                hour += 12
            elif ampm == "am" and hour == 12:
                hour = 0
            time_ist = f"{hour:02d}:{minute:02d}"
        else:
            t24 = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", lowered)
            if t24:
                time_ist = f"{int(t24.group(1)):02d}:{int(t24.group(2)):02d}"
            else:
                tm_tamil = re.search(r"(\d{1,2})\s*(?:manikku|maniku|மணிக்கு|மணி)", lowered)
                if tm_tamil:
                    hour = int(tm_tamil.group(1))
                    if any(w in lowered for w in ("evening", "saayangaalam", "night", "மாலை", "இரவு")) and hour < 12:
                        hour += 12
                    time_ist = f"{hour:02d}:00"

        date_str = target_date.strftime("%Y-%m-%d") if (time_ist or date_match or target_date != ref_ist.date()) else None
        due_utc = parse_date_time_ist(date_str, time_ist, timezone_name, ref_ist) if (date_str or time_ist) else None

        sensitive = _detect_sensitive_action(text)
        priority = "high" if any(w in lowered for w in ("urgent", "asap", "important", "avasarama")) else "normal"
        clean_title = text.strip()
        if len(clean_title) > 120:
            clean_title = clean_title[:117] + "..."

        return ExtractedTask(
            title=clean_title,
            description=None,
            date_ist=date_str,
            time_ist=time_ist,
            due_at_utc=due_utc,
            timezone=timezone_name,
            language=lang,
            priority=priority,
            requires_confirmation=sensitive is not None,
            confirmation_action_type=sensitive,
            confidence=0.7,
        )

    def parse_reschedule_expression(
        self,
        text: str,
        timezone_name: str = "Asia/Kolkata",
        reference_ist: datetime | None = None,
    ) -> tuple[datetime | None, str | None]:
        """Parse and strictly validate a spoken/text reschedule time in Tamil, English, or Tanglish.

        Returns (utc_datetime, error_message). Never guesses when date/time is invalid.
        """
        cleaned = (text or "").strip()
        if not cleaned:
            return None, "No reschedule date or time was provided."

        lowered = cleaned.lower()
        ref_ist = reference_ist or now_ist(timezone_name)
        now_utc = ref_ist.astimezone(timezone.utc)

        # Reject obviously invalid explicit dates like 2026-02-30 or month-day like February 30
        iso_date_m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", lowered)
        if iso_date_m:
            try:
                datetime.strptime(iso_date_m.group(0), "%Y-%m-%d")
            except ValueError:
                return None, f"Invalid calendar date: '{iso_date_m.group(0)}'."

        month_day_m = re.search(
            r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\s+(\d{1,2})\b",
            lowered,
        )
        if month_day_m:
            month_name, day_num = month_day_m.group(1), int(month_day_m.group(2))
            try:
                dt_m = datetime.strptime(f"{ref_ist.year} {month_name} {day_num}", "%Y %B %d")
                target_d = dt_m.date()
            except ValueError:
                return None, f"Invalid calendar date: '{month_name.title()} {day_num}'."
        else:
            target_d = None

        # Reject invalid explicit clock times like 25:99 or 13:00 pm
        colon_m = re.search(r"\b(\d{1,2}):(\d{2})\s*(am|pm)?\b", lowered)
        if colon_m:
            h, m, ap = int(colon_m.group(1)), int(colon_m.group(2)), colon_m.group(3)
            if m > 59 or (ap and (h < 1 or h > 12)) or (not ap and h > 23):
                return None, f"Invalid time: '{colon_m.group(0).strip()}'."

        # Relative Tamil / Tanglish / English durations
        if "அரை மணி" in cleaned or "half an hour" in lowered or "half hour" in lowered:
            return now_utc + timedelta(minutes=30), None
        if "ஒரு மணி" in cleaned:
            return now_utc + timedelta(hours=1), None

        word_nums = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "an": 1}
        mins_m = re.search(r"\b(\d+)\s*(?:min|mins|minute|minutes|nimisham|நிமிடம்|நிமிஷம்)\b", lowered)
        if mins_m:
            mins = int(mins_m.group(1))
            if mins < 1 or mins > 10080:
                return None, f"Minutes out of range (1-10080): {mins}."
            return now_utc + timedelta(minutes=mins), None

        hrs_m = re.search(
            r"\b(\d+|one|two|three|four|five|six|an)\s*(?:hr|hrs|hour|hours|mani\s*neram|மணி\s*நேரம்)\b",
            lowered,
        )
        if hrs_m:
            raw_h = hrs_m.group(1)
            hrs = int(raw_h) if raw_h.isdigit() else word_nums.get(raw_h, 0)
            if hrs < 1 or hrs > 168:
                return None, f"Hours out of range (1-168): {raw_h}."
            return now_utc + timedelta(hours=hrs), None

        # Explicit date/time extraction (require explicit clock time for rescheduling; don't silently guess 09:00)
        extracted = self._extract_task_fallback(cleaned, timezone_name, ref_ist)
        if target_d is not None:
            if not extracted.time_ist:
                return (
                    None,
                    f"Time is ambiguous for '{cleaned}'. Please clarify the exact time (for example, '9:00 AM' or '20:30').",
                )
            try:
                due_utc = parse_date_time_ist(
                    target_d.strftime("%Y-%m-%d"), extracted.time_ist, timezone_name, ref_ist, strict=True
                )
            except ValueError as exc:
                return None, str(exc)
        else:
            if not extracted.time_ist:
                return (
                    None,
                    f"Time is ambiguous for '{cleaned}'. Please clarify the exact time (for example, '8:30 PM' or 'in 30 minutes').",
                )
            due_utc = extracted.due_at_utc

        if due_utc is None:
            return None, f"Could not understand a valid date or time from '{cleaned}'."

        if "yesterday" in lowered or "நேற்று" in cleaned or due_utc <= now_utc:
            return None, f"Requested time ({to_ist(due_utc, timezone_name).strftime('%Y-%m-%d %I:%M %p IST')}) is in the past."

        return due_utc, None

    def process_conversation_turn(
        self,
        user_utterance: str,
        active_task_title: str | None = None,
        preferred_language: str = "tanglish",
        timezone_name: str = "Asia/Kolkata",
        conversation_history: list[dict[str, str]] | None = None,
    ) -> ConversationDecision:
        """Process a spoken or text user response during an active call or chat."""
        ref = now_ist(timezone_name)
        if self._client:
            try:
                return self._process_turn_via_groq(
                    user_utterance, active_task_title, preferred_language, timezone_name, ref, conversation_history
                )
            except Exception as exc:
                logger.warning("Groq conversation turn failed, using fallback: %s", exc)
        return self._process_turn_fallback(user_utterance, active_task_title, preferred_language)

    def _process_turn_via_groq(
        self,
        user_utterance: str,
        active_task_title: str | None,
        preferred_language: str,
        timezone_name: str,
        ref_ist: datetime,
        history: list[dict[str, str]] | None,
    ) -> ConversationDecision:
        system_prompt = (
            "You are JARVIS, a polite, natural Indian personal AI calling assistant speaking Tamil, English, or Tanglish. "
            f"Preferred language: {preferred_language}. Current time ({timezone_name}): {ref_ist.strftime('%Y-%m-%d %H:%M')}. "
            f"Current reminder task: {active_task_title or 'None'}. "
            "Never execute bookings, purchases, payments, or external commitments without explicit confirmation. "
            "Return ONLY valid JSON with keys: "
            "reply_text, language ('tamil'|'english'|'tanglish'), "
            "intent ('chat'|'complete_task'|'reschedule_task'|'cancel_task'|'create_task'|'request_confirmation'|'end_call'), "
            "reschedule_date_ist (YYYY-MM-DD or null), reschedule_time_ist (HH:MM or null), "
            "reschedule_minutes (int or null, e.g., 30 if '30 mins apram'), "
            "new_task_title (string or null), requires_confirmation (bool), "
            "confirmation_action_type (string or null), confirmation_summary (string or null)."
        )
        messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
        if history:
            messages.extend(history[-6:])
        messages.append({"role": "user", "content": user_utterance})

        completion = self._client.chat.completions.create(
            model=self.model,
            temperature=self.temperature,
            response_format={"type": "json_object"},
            messages=messages,
        )
        raw = completion.choices[0].message.content or "{}"
        data: dict[str, Any] = json.loads(raw)
        return ConversationDecision(**data)

    def _process_turn_fallback(
        self, utterance: str, active_task_title: str | None, preferred_language: str
    ) -> ConversationDecision:
        lowered = utterance.lower()
        lang = detect_language_heuristic(utterance) or preferred_language

        sensitive = _detect_sensitive_action(utterance)
        if sensitive:
            return ConversationDecision(
                reply_text="Idhu booking/payment action-aa irukku. Confirm pannalama? Yes or No sollunga.",
                language=lang,
                intent="request_confirmation",
                requires_confirmation=True,
                confirmation_action_type=sensitive,
                confirmation_summary=utterance,
            )

        if any(w in lowered for w in ("cancel", "vendaam", "vendam", "stop", "வேண்டாம்")):
            return ConversationDecision(
                reply_text=f"Okay, '{active_task_title or 'this reminder'}' cancel panniten.",
                language=lang,
                intent="cancel_task",
            )

        if any(w in lowered for w in ("done", "complete", "completed", "mudichiten", "finish", "panniten", "முடிச்சிட்டேன்")):
            return ConversationDecision(
                reply_text=f"Super! '{active_task_title or 'task'}' completed-nu mark panniten.",
                language=lang,
                intent="complete_task",
            )

        word_nums = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "an": 1}
        mins_match = re.search(r"(\d+)\s*(?:min|minute|minutes|nimisham)", lowered)
        hours_match = re.search(r"(\d+|one|two|three|four|five|six|an)\s*(?:hr|hrs|hour|hours|mani\s*neram)", lowered)
        if mins_match or hours_match or any(w in lowered for w in ("postpone", "reschedule", "later", "apram", "apparam", "மாத்து")):
            if mins_match:
                mins = int(mins_match.group(1))
            elif hours_match:
                raw_h = hours_match.group(1)
                hrs = int(raw_h) if raw_h.isdigit() else word_nums.get(raw_h, 1)
                mins = hrs * 60
            else:
                mins = 30
            return ConversationDecision(
                reply_text=f"Seri, {mins} minutes apram thirumba remind panren.",
                language=lang,
                intent="reschedule_task",
                reschedule_minutes=mins,
            )

        if any(w in lowered for w in ("bye", "thanks", "thank you", "nandri", "ok bye")):
            return ConversationDecision(
                reply_text="Nandri! Take care, bye.",
                language=lang,
                intent="end_call",
            )

        return ConversationDecision(
            reply_text="Purinjidhu. Vera edhavadhu help venuma?",
            language=lang,
            intent="chat",
        )
