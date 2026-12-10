"""Bangladesh (Asia/Dhaka) timestamp parsing and calendar utilities."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

DHAKA_TZ = ZoneInfo("Asia/Dhaka")
DHAKA_FIXED_OFFSET = timezone(timedelta(hours=6))

_TS_REGEX = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})\+06:00$")
_DATE_REGEX = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")


def parse_dhaka_timestamp(value: str) -> datetime:
    """Parse strict YYYY-MM-DDTHH:MM:SS+06:00 timestamp into Asia/Dhaka aware datetime."""
    match = _TS_REGEX.match(value)
    if not match:
        raise ValueError(f"Invalid Bangladesh timestamp format: {value!r}")
    year, month, day, hour, minute, second = map(int, match.groups())
    # Construct in UTC+06:00 and convert to Asia/Dhaka ZoneInfo
    dt = datetime(year, month, day, hour, minute, second, tzinfo=DHAKA_FIXED_OFFSET)
    return dt.astimezone(DHAKA_TZ)


def parse_date_yyyy_mm_dd(value: str) -> date:
    """Parse strict YYYY-MM-DD calendar date."""
    match = _DATE_REGEX.match(value)
    if not match:
        raise ValueError(f"Invalid date format: {value!r}")
    year, month, day = map(int, match.groups())
    return date(year, month, day)


def dhaka_hour(dt: datetime) -> int:
    """Return 0-23 Dhaka clock hour for a timezone-aware datetime."""
    return dt.astimezone(DHAKA_TZ).hour


def dhaka_hour_bucket(dt: datetime) -> tuple[date, int]:
    """Return (Dhaka calendar date, Dhaka hour) bucket for analyst capacity tracking."""
    local_dt = dt.astimezone(DHAKA_TZ)
    return (local_dt.date(), local_dt.hour)


def whole_minutes_between(earlier: datetime, later: datetime) -> int:
    """Return whole minutes rounded down from earlier to later."""
    delta_seconds = int(later.timestamp()) - int(earlier.timestamp())
    return delta_seconds // 60


def epoch_seconds(dt: datetime) -> int:
    """Return exact integer Unix epoch seconds for a whole-second datetime."""
    return int(dt.timestamp())
