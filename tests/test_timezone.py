"""Tests for Asia/Kolkata timezone normalization and quiet-hours calculations."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from services.timezone_utils import (
    is_in_quiet_hours,
    next_allowed_time_after_quiet_hours,
    parse_date_time_ist,
    to_ist,
)


def test_parse_date_time_ist_converts_to_utc():
    # 09:00 IST == 03:30 UTC
    dt_utc = parse_date_time_ist("2026-12-20", "09:00", "Asia/Kolkata")
    assert dt_utc is not None
    assert dt_utc.tzinfo == timezone.utc
    assert dt_utc.hour == 3
    assert dt_utc.minute == 30

    dt_ist = to_ist(dt_utc, "Asia/Kolkata")
    assert dt_ist.hour == 9
    assert dt_ist.minute == 0


def test_overnight_quiet_hours_detection():
    ist = ZoneInfo("Asia/Kolkata")
    # 23:30 IST -> inside 22:00-07:00
    late_night_utc = datetime(2026, 12, 20, 23, 30, tzinfo=ist).astimezone(timezone.utc)
    assert is_in_quiet_hours(late_night_utc, "22:00", "07:00", "Asia/Kolkata") is True

    # 06:15 IST -> inside 22:00-07:00
    early_morning_utc = datetime(2026, 12, 21, 6, 15, tzinfo=ist).astimezone(timezone.utc)
    assert is_in_quiet_hours(early_morning_utc, "22:00", "07:00", "Asia/Kolkata") is True

    # 10:00 IST -> outside 22:00-07:00
    daytime_utc = datetime(2026, 12, 21, 10, 0, tzinfo=ist).astimezone(timezone.utc)
    assert is_in_quiet_hours(daytime_utc, "22:00", "07:00", "Asia/Kolkata") is False


def test_next_allowed_time_after_quiet_hours():
    ist = ZoneInfo("Asia/Kolkata")
    late_night_utc = datetime(2026, 12, 20, 23, 30, tzinfo=ist).astimezone(timezone.utc)
    next_utc = next_allowed_time_after_quiet_hours(late_night_utc, "22:00", "07:00", "Asia/Kolkata")
    next_ist = to_ist(next_utc, "Asia/Kolkata")
    assert next_ist.date().isoformat() == "2026-12-21"
    assert next_ist.hour == 7
    assert next_ist.minute == 0
