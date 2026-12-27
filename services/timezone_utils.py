"""Timezone utilities anchored to Asia/Kolkata (IST) with UTC storage helpers."""

import re
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

IST_ZONE = ZoneInfo("Asia/Kolkata")
UTC_ZONE = timezone.utc


def get_zone(tz_name: str = "Asia/Kolkata") -> ZoneInfo:
    """Return ZoneInfo for the given timezone, defaulting to Asia/Kolkata."""
    return ZoneInfo(tz_name or "Asia/Kolkata")


def now_ist(tz_name: str = "Asia/Kolkata") -> datetime:
    """Return current timezone-aware datetime in IST (or given tz)."""
    return datetime.now(get_zone(tz_name))


def to_utc(dt: datetime, default_tz: str = "Asia/Kolkata") -> datetime:
    """Normalize a naive or aware datetime to UTC."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=get_zone(default_tz))
    return dt.astimezone(UTC_ZONE)


def to_ist(dt: datetime, tz_name: str = "Asia/Kolkata") -> datetime:
    """Convert a UTC (or naive-UTC) datetime to Asia/Kolkata."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC_ZONE)
    return dt.astimezone(get_zone(tz_name))


def parse_date_time_ist(
    date_str: str | None,
    time_str: str | None,
    tz_name: str = "Asia/Kolkata",
    reference_ist: datetime | None = None,
    strict: bool = False,
) -> datetime | None:
    """Combine YYYY-MM-DD and HH:MM strings into a UTC datetime from IST."""
    if not date_str and not time_str:
        return None
    ref = reference_ist or now_ist(tz_name)
    target_date = ref.date()
    if date_str:
        target_date = datetime.strptime(date_str.strip(), "%Y-%m-%d").date()

    target_time = time(9, 0)
    if time_str:
        cleaned = re.sub(r"(\d)\.(\d{2})", r"\1:\2", time_str.strip())
        matched = False
        for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p", "%I %p", "%I:%M%p", "%I%p"):
            try:
                target_time = datetime.strptime(cleaned.upper(), fmt).time()
                matched = True
                break
            except ValueError:
                continue
        if strict and not matched:
            raise ValueError(f"Invalid time format: '{time_str}'")

    local_dt = datetime.combine(target_date, target_time, tzinfo=get_zone(tz_name))
    return to_utc(local_dt, tz_name)


def parse_hhmm(hhmm: str) -> time:
    """Parse HH:MM string into a time object."""
    parts = hhmm.strip().split(":")
    return time(int(parts[0]), int(parts[1]))


def is_in_quiet_hours(
    check_dt_utc: datetime,
    quiet_start: str,
    quiet_end: str,
    tz_name: str = "Asia/Kolkata",
) -> bool:
    """Return True if check_dt_utc falls inside quiet hours in the user's timezone."""
    local_dt = to_ist(check_dt_utc, tz_name)
    current_t = local_dt.time()
    start_t = parse_hhmm(quiet_start)
    end_t = parse_hhmm(quiet_end)

    if start_t == end_t:
        return False
    if start_t < end_t:
        return start_t <= current_t < end_t
    # Overnight window (e.g. 22:00 -> 07:00)
    return current_t >= start_t or current_t < end_t


def next_allowed_time_after_quiet_hours(
    check_dt_utc: datetime,
    quiet_start: str,
    quiet_end: str,
    tz_name: str = "Asia/Kolkata",
) -> datetime:
    """Compute the next UTC datetime right after quiet hours end."""
    if not is_in_quiet_hours(check_dt_utc, quiet_start, quiet_end, tz_name):
        return check_dt_utc

    local_dt = to_ist(check_dt_utc, tz_name)
    end_t = parse_hhmm(quiet_end)
    start_t = parse_hhmm(quiet_start)
    zone = get_zone(tz_name)

    candidate_date = local_dt.date()
    if start_t > end_t and local_dt.time() >= start_t:
        candidate_date = candidate_date + timedelta(days=1)

    next_local = datetime.combine(candidate_date, end_t, tzinfo=zone)
    return to_utc(next_local, tz_name)
