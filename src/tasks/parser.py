"""Parse schedule strings into APScheduler trigger params."""

import re
from dataclasses import dataclass

_EVERY_RE = re.compile(
    r"^every\s+(\d+)\s*(m|min|mins|minutes?|h|hrs?|hours?|d|days?)$",
    re.IGNORECASE,
)

_DAILY_RE = re.compile(
    r"^daily(?:\s+(?:at\s+)?(\d{1,2}):(\d{2}))?$",
    re.IGNORECASE,
)

_WEEKDAYS_RE = re.compile(
    r"^weekdays(?:\s+(?:at\s+)?(\d{1,2}):(\d{2}))?$",
    re.IGNORECASE,
)

_WEEKLY_DAY_RE = re.compile(
    r"^every\s+"
    r"(monday|mon|tuesday|tue|tues|wednesday|wed|thursday|thu|thur|thurs|friday|fri|saturday|sat|sunday|sun)"
    r"(?:\s+(?:at\s+)?(\d{1,2}):(\d{2}))?$",
    re.IGNORECASE,
)

_CRON_RE = re.compile(
    r"^cron\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)$",
    re.IGNORECASE,
)

# Limits
MIN_INTERVAL_MINUTES = 1
MAX_INTERVAL_DAYS = 30

_DAY_ALIASES = {
    "monday": "mon",
    "mon": "mon",
    "tuesday": "tue",
    "tue": "tue",
    "tues": "tue",
    "wednesday": "wed",
    "wed": "wed",
    "thursday": "thu",
    "thu": "thu",
    "thur": "thu",
    "thurs": "thu",
    "friday": "fri",
    "fri": "fri",
    "saturday": "sat",
    "sat": "sat",
    "sunday": "sun",
    "sun": "sun",
}


@dataclass
class ParsedSchedule:
    schedule_type: str  # "interval" or "cron"
    schedule_params: dict
    description: str


def parse_schedule(raw: str) -> ParsedSchedule | None:
    """Parse a schedule string. Returns None on failure."""
    raw = raw.strip()

    # "every 5m", "every 6h", "every 2d"
    m = _EVERY_RE.match(raw)
    if m:
        value = int(m.group(1))
        unit = m.group(2).lower()
        if unit.startswith("m"):
            if value < MIN_INTERVAL_MINUTES or value > MAX_INTERVAL_DAYS * 24 * 60:
                return None
            return ParsedSchedule("interval", {"minutes": value}, f"every {value}m")
        elif unit.startswith("h"):
            if value < 1 or value > MAX_INTERVAL_DAYS * 24:
                return None
            return ParsedSchedule("interval", {"hours": value}, f"every {value}h")
        elif unit.startswith("d"):
            if value < 1 or value > MAX_INTERVAL_DAYS:
                return None
            return ParsedSchedule("interval", {"days": value}, f"every {value}d")

    # "daily" or "daily 09:00" or "daily at 09:00"
    m = _DAILY_RE.match(raw)
    if m:
        hour = int(m.group(1)) if m.group(1) else 9
        minute = int(m.group(2)) if m.group(2) else 0
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        return ParsedSchedule(
            "cron",
            {"hour": hour, "minute": minute},
            f"daily at {hour:02d}:{minute:02d}",
        )

    # "weekdays" or "weekdays 14:00" or "weekdays at 14:00"
    m = _WEEKDAYS_RE.match(raw)
    if m:
        hour = int(m.group(1)) if m.group(1) else 9
        minute = int(m.group(2)) if m.group(2) else 0
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        return ParsedSchedule(
            "cron",
            {"day_of_week": "mon-fri", "hour": hour, "minute": minute},
            f"weekdays at {hour:02d}:{minute:02d}",
        )

    # "every Friday" or "every Friday at 12:15"
    m = _WEEKLY_DAY_RE.match(raw)
    if m:
        day_raw = m.group(1).lower()
        day = _DAY_ALIASES[day_raw]
        hour = int(m.group(2)) if m.group(2) else 9
        minute = int(m.group(3)) if m.group(3) else 0
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return None
        return ParsedSchedule(
            "cron",
            {"day_of_week": day, "hour": hour, "minute": minute},
            f"every {day.capitalize()} at {hour:02d}:{minute:02d}",
        )

    # "cron 0 */6 * * *" — raw cron expression (minute hour day month day_of_week)
    m = _CRON_RE.match(raw)
    if m:
        return ParsedSchedule(
            "cron",
            {
                "minute": m.group(1),
                "hour": m.group(2),
                "day": m.group(3),
                "month": m.group(4),
                "day_of_week": m.group(5),
            },
            f"cron {m.group(1)} {m.group(2)} {m.group(3)} {m.group(4)} {m.group(5)}",
        )

    return None
