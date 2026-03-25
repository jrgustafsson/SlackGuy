import calendar
import logging
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from src.config import settings
from src.db.database import async_session
from src.db.models import Reminder

logger = logging.getLogger(__name__)

# ── One-shot time patterns ──────────────────────────────────────────────────

# "in 5 min", "in 2 hours", "in 3 days", "in 1 week"
_TIME_RE = re.compile(
    r"\bin\s+(\d+)\s*(m(?:in(?:ute)?s?)?|h(?:(?:ou)?rs?)?|d(?:ays?)?|w(?:eeks?)?)\b",
    re.IGNORECASE,
)
_TOMORROW_RE = re.compile(r"\btomorrow\b", re.IGNORECASE)
_NEXT_WEEK_RE = re.compile(r"\bnext\s+week\b", re.IGNORECASE)
_NEXT_MONTH_RE = re.compile(r"\bnext\s+month\b", re.IGNORECASE)

# ── Recurring patterns ──────────────────────────────────────────────────────

_DAY_NAMES = {
    "monday": "mon", "mon": "mon",
    "tuesday": "tue", "tue": "tue", "tues": "tue",
    "wednesday": "wed", "wed": "wed",
    "thursday": "thu", "thu": "thu", "thurs": "thu",
    "friday": "fri", "fri": "fri",
    "saturday": "sat", "sat": "sat",
    "sunday": "sun", "sun": "sun",
}
_DAY_NAMES_PATTERN = "|".join(sorted(_DAY_NAMES.keys(), key=len, reverse=True))

# "the 12th every month", "every month on the 12th", "monthly on the 12th"
_MONTHLY_RE = re.compile(
    r"(?:"
    r"(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?every\s+month"
    r"|every\s+month\s+(?:on\s+)?(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?"
    r"|monthly\s+(?:on\s+)?(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?"
    r")",
    re.IGNORECASE,
)

# "every Monday", "every tuesday", "weekly on Friday"
_WEEKLY_RE = re.compile(
    rf"(?:every|weekly\s+(?:on\s+)?)\s*({_DAY_NAMES_PATTERN})",
    re.IGNORECASE,
)

# "every day", "daily"
_DAILY_RE = re.compile(r"\b(?:every\s+day|daily)\b", re.IGNORECASE)

# Optional "at HH:MM" or "at H" for time of day
_AT_TIME_RE = re.compile(
    r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(?:am|pm)?\b",
    re.IGNORECASE,
)

# Noise words between "remind me" and the actual reminder text
_PREFIX_NOISE = re.compile(r"^(to|about|that)\s+", re.IGNORECASE)


@dataclass
class ParsedReminder:
    """Result of parsing a reminder message."""
    delay: timedelta | None       # For one-shot reminders
    text: str                     # Cleaned reminder text
    recurrence: str | None = None # e.g., "monthly:12", "weekly:mon", "daily"
    recurrence_display: str | None = None  # Human-readable, e.g. "the 12th of every month"


def _extract_at_time(text: str) -> tuple[int, int, str]:
    """Extract optional 'at HH:MM' and return (hour, minute, cleaned_text). Default 09:00."""
    match = _AT_TIME_RE.search(text)
    if match:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        cleaned = text[: match.start()] + text[match.end() :]
        return hour, minute, cleaned
    return 9, 0, text


def _next_monthly(day: int, hour: int = 9, minute: int = 0) -> timedelta:
    """Compute delay until the next occurrence of a given day-of-month."""
    now = datetime.now(timezone.utc)
    # Try this month first
    _, max_day = calendar.monthrange(now.year, now.month)
    target_day = min(day, max_day)
    candidate = now.replace(day=target_day, hour=hour, minute=minute, second=0, microsecond=0)
    if candidate > now:
        return candidate - now
    # Next month
    if now.month == 12:
        next_month, next_year = 1, now.year + 1
    else:
        next_month, next_year = now.month + 1, now.year
    _, max_day = calendar.monthrange(next_year, next_month)
    target_day = min(day, max_day)
    candidate = now.replace(year=next_year, month=next_month, day=target_day,
                            hour=hour, minute=minute, second=0, microsecond=0)
    return candidate - now


def _next_weekly(day_of_week: str, hour: int = 9, minute: int = 0) -> timedelta:
    """Compute delay until the next occurrence of a given weekday."""
    day_map = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
    target = day_map[day_of_week]
    now = datetime.now(timezone.utc)
    today_target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    days_ahead = (target - now.weekday()) % 7
    if days_ahead == 0 and now >= today_target:
        days_ahead = 7
    return (today_target + timedelta(days=days_ahead)) - now


def _next_daily(hour: int = 9, minute: int = 0) -> timedelta:
    """Compute delay until the next occurrence of a daily reminder."""
    now = datetime.now(timezone.utc)
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate - now


def parse_reminder(text: str) -> ParsedReminder:
    """Parse time expression and reminder text.

    Returns a ParsedReminder with either a one-shot delay or recurrence info.
    """
    cleaned = text

    # ── Try recurring patterns first ────────────────────────────────────

    # Monthly: "the 12th every month", "every month on the 12th", "monthly on the 12th"
    match = _MONTHLY_RE.search(text)
    if match:
        day = int(match.group(1) or match.group(2) or match.group(3))
        if 1 <= day <= 31:
            cleaned = text[: match.start()] + text[match.end() :]
            hour, minute, cleaned = _extract_at_time(cleaned)
            cleaned = re.sub(r"\s+", " ", cleaned).strip()
            cleaned = _PREFIX_NOISE.sub("", cleaned).strip()
            delay = _next_monthly(day, hour, minute)
            return ParsedReminder(
                delay=delay,
                text=cleaned,
                recurrence=f"monthly:{day}:{hour:02d}:{minute:02d}",
                recurrence_display=f"the {_ordinal(day)} of every month at {hour:02d}:{minute:02d} UTC",
            )

    # Weekly: "every Monday", "weekly on Friday"
    match = _WEEKLY_RE.search(text)
    if match:
        day_name = match.group(1).lower()
        day_short = _DAY_NAMES.get(day_name)
        if day_short:
            cleaned = text[: match.start()] + text[match.end() :]
            hour, minute, cleaned = _extract_at_time(cleaned)
            cleaned = re.sub(r"\s+", " ", cleaned).strip()
            cleaned = _PREFIX_NOISE.sub("", cleaned).strip()
            delay = _next_weekly(day_short, hour, minute)
            return ParsedReminder(
                delay=delay,
                text=cleaned,
                recurrence=f"weekly:{day_short}:{hour:02d}:{minute:02d}",
                recurrence_display=f"every {day_name.capitalize()} at {hour:02d}:{minute:02d} UTC",
            )

    # Daily: "every day", "daily"
    match = _DAILY_RE.search(text)
    if match:
        cleaned = text[: match.start()] + text[match.end() :]
        hour, minute, cleaned = _extract_at_time(cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        cleaned = _PREFIX_NOISE.sub("", cleaned).strip()
        delay = _next_daily(hour, minute)
        return ParsedReminder(
            delay=delay,
            text=cleaned,
            recurrence=f"daily:{hour:02d}:{minute:02d}",
            recurrence_display=f"every day at {hour:02d}:{minute:02d} UTC",
        )

    # ── One-shot patterns ───────────────────────────────────────────────

    delay = None

    match = _TIME_RE.search(text)
    if match:
        amount = int(match.group(1))
        unit = match.group(2)[0].lower()
        if unit == "m":
            delay = timedelta(minutes=amount)
        elif unit == "h":
            delay = timedelta(hours=amount)
        elif unit == "d":
            delay = timedelta(days=amount)
        elif unit == "w":
            delay = timedelta(weeks=amount)
        cleaned = text[: match.start()] + text[match.end() :]
    elif _TOMORROW_RE.search(text):
        delay = timedelta(days=1)
        cleaned = _TOMORROW_RE.sub("", text)
    elif _NEXT_WEEK_RE.search(text):
        delay = timedelta(weeks=1)
        cleaned = _NEXT_WEEK_RE.sub("", text)
    elif _NEXT_MONTH_RE.search(text):
        delay = timedelta(days=30)
        cleaned = _NEXT_MONTH_RE.sub("", text)

    # Clean up leftover whitespace and noise words
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = _PREFIX_NOISE.sub("", cleaned).strip()

    return ParsedReminder(delay=delay, text=cleaned)


def _ordinal(n: int) -> str:
    """Return ordinal string for a number: 1 -> '1st', 12 -> '12th', etc."""
    if 11 <= n % 100 <= 13:
        return f"{n}th"
    return f"{n}{('th', 'st', 'nd', 'rd', 'th')[min(n % 10, 4)]}"


async def create_reminder(
    user_id: str,
    reminder_text: str,
    delay: timedelta,
    channel_id: str | None = None,
    thread_ts: str | None = None,
    source_url: str | None = None,
    recurrence: str | None = None,
    target: str = "dm",
) -> Reminder:
    """Store a reminder in the database and schedule it.

    Args:
        target: "dm" to DM the creator, "channel" to post in channel_id.
    """
    remind_at = datetime.now(timezone.utc) + delay
    reminder = Reminder(
        id=uuid.uuid4(),
        user_id=user_id,
        channel_id=channel_id,
        thread_ts=thread_ts,
        reminder_text=reminder_text,
        source_url=source_url,
        remind_at=remind_at,
        recurrence=recurrence,
        target=target,
    )

    async with async_session() as session:
        session.add(reminder)
        await session.commit()
        await session.refresh(reminder)

    _schedule_reminder(reminder)
    logger.info(
        "Reminder %s scheduled for %s (recurrence=%s)",
        reminder.id, remind_at, recurrence,
    )
    return reminder


def _schedule_reminder(reminder: Reminder):
    """Add an APScheduler job for this reminder (one-shot or recurring)."""
    from src.scheduler.jobs import get_scheduler

    scheduler = get_scheduler()
    if scheduler is None:
        logger.warning("Scheduler not available, reminder %s won't fire", reminder.id)
        return

    job_id = f"reminder_{reminder.id}"

    if reminder.recurrence:
        trigger_kwargs = _recurrence_to_cron(reminder.recurrence)
        scheduler.add_job(
            _deliver_reminder_sync,
            "cron",
            args=[str(reminder.id)],
            id=job_id,
            replace_existing=True,
            **trigger_kwargs,
        )
    else:
        scheduler.add_job(
            _deliver_reminder_sync,
            "date",
            run_date=reminder.remind_at,
            args=[str(reminder.id)],
            id=job_id,
            replace_existing=True,
        )


def _recurrence_to_cron(recurrence: str) -> dict:
    """Convert a recurrence string to APScheduler cron trigger kwargs."""
    parts = recurrence.split(":")
    kind = parts[0]

    if kind == "monthly":
        # monthly:12:09:00
        day = int(parts[1])
        hour = int(parts[2]) if len(parts) > 2 else 9
        minute = int(parts[3]) if len(parts) > 3 else 0
        return {"day": day, "hour": hour, "minute": minute}
    elif kind == "weekly":
        # weekly:mon:09:00
        dow = parts[1]
        hour = int(parts[2]) if len(parts) > 2 else 9
        minute = int(parts[3]) if len(parts) > 3 else 0
        return {"day_of_week": dow, "hour": hour, "minute": minute}
    elif kind == "daily":
        # daily:09:00
        hour = int(parts[1]) if len(parts) > 1 else 9
        minute = int(parts[2]) if len(parts) > 2 else 0
        return {"hour": hour, "minute": minute}
    else:
        logger.warning("Unknown recurrence kind: %s", kind)
        return {"hour": 9, "minute": 0}


def _deliver_reminder_sync(reminder_id: str):
    """Sync wrapper called by APScheduler."""
    from src.async_loop import run_async

    try:
        run_async(_deliver_reminder(uuid.UUID(reminder_id)))
    except Exception:
        logger.exception("Failed to deliver reminder %s", reminder_id)


async def _deliver_reminder(reminder_id: uuid.UUID):
    """Send the reminder to the user as a DM."""
    from slack_sdk import WebClient

    async with async_session() as session:
        reminder = await session.get(Reminder, reminder_id)
        if not reminder or reminder.is_delivered:
            return

        client = WebClient(token=settings.slack_bot_token)

        text = f":bell: *Reminder:* {reminder.reminder_text}"
        if reminder.source_url:
            text += f"\n<{reminder.source_url}|View original message>"
        if reminder.recurrence:
            display = _recurrence_display(reminder.recurrence)
            text += f"\n:repeat: _Recurring {display}. Say_ `cancel reminder {str(reminder.id)[:8]}` _to stop._"

        # Post to channel or DM based on target
        if reminder.target == "channel" and reminder.channel_id:
            client.chat_postMessage(channel=reminder.channel_id, text=text)
        else:
            client.chat_postMessage(channel=reminder.user_id, text=text)

        if reminder.recurrence:
            # Update remind_at to next fire time for display purposes
            delay = _next_recurrence_delay(reminder.recurrence)
            reminder.remind_at = datetime.now(timezone.utc) + delay
        else:
            reminder.is_delivered = True

        await session.commit()

    logger.info("Reminder %s delivered to %s", reminder_id, reminder.user_id)


def _next_recurrence_delay(recurrence: str) -> timedelta:
    """Compute delay until the next recurrence after now."""
    parts = recurrence.split(":")
    kind = parts[0]
    if kind == "monthly":
        day = int(parts[1])
        hour = int(parts[2]) if len(parts) > 2 else 9
        minute = int(parts[3]) if len(parts) > 3 else 0
        return _next_monthly(day, hour, minute)
    elif kind == "weekly":
        dow = parts[1]
        hour = int(parts[2]) if len(parts) > 2 else 9
        minute = int(parts[3]) if len(parts) > 3 else 0
        return _next_weekly(dow, hour, minute)
    elif kind == "daily":
        hour = int(parts[1]) if len(parts) > 1 else 9
        minute = int(parts[2]) if len(parts) > 2 else 0
        return _next_daily(hour, minute)
    return timedelta(days=1)


def _recurrence_display(recurrence: str) -> str:
    """Human-readable recurrence description."""
    parts = recurrence.split(":")
    kind = parts[0]
    if kind == "monthly":
        day = int(parts[1])
        hour = int(parts[2]) if len(parts) > 2 else 9
        minute = int(parts[3]) if len(parts) > 3 else 0
        return f"the {_ordinal(day)} of every month at {hour:02d}:{minute:02d} UTC"
    elif kind == "weekly":
        dow = parts[1]
        hour = int(parts[2]) if len(parts) > 2 else 9
        minute = int(parts[3]) if len(parts) > 3 else 0
        day_full = {"mon": "Monday", "tue": "Tuesday", "wed": "Wednesday",
                    "thu": "Thursday", "fri": "Friday", "sat": "Saturday",
                    "sun": "Sunday"}.get(dow, dow)
        return f"every {day_full} at {hour:02d}:{minute:02d} UTC"
    elif kind == "daily":
        hour = int(parts[1]) if len(parts) > 1 else 9
        minute = int(parts[2]) if len(parts) > 2 else 0
        return f"every day at {hour:02d}:{minute:02d} UTC"
    return recurrence


async def list_user_reminders(user_id: str) -> list[Reminder]:
    """Return all active (non-delivered) reminders for a user."""
    async with async_session() as session:
        result = await session.execute(
            select(Reminder)
            .where(Reminder.user_id == user_id, Reminder.is_delivered.is_(False))
            .order_by(Reminder.remind_at)
        )
        return list(result.scalars().all())


async def cancel_reminder(reminder_id: uuid.UUID, user_id: str) -> bool:
    """Cancel a reminder. Returns True if found and cancelled."""
    from src.scheduler.jobs import get_scheduler

    async with async_session() as session:
        reminder = await session.get(Reminder, reminder_id)
        if not reminder or reminder.user_id != user_id:
            return False
        if reminder.is_delivered and not reminder.recurrence:
            return False  # Already delivered one-shot

        reminder.is_delivered = True
        await session.commit()

    # Remove the scheduler job
    scheduler = get_scheduler()
    if scheduler:
        job_id = f"reminder_{reminder_id}"
        try:
            scheduler.remove_job(job_id)
        except Exception:
            pass  # Job may not exist if already fired

    logger.info("Reminder %s cancelled by %s", reminder_id, user_id)
    return True


async def reload_pending_reminders():
    """Reload undelivered reminders from DB and schedule them (called on startup)."""
    now = datetime.now(timezone.utc)

    async with async_session() as session:
        result = await session.execute(
            select(Reminder).where(Reminder.is_delivered.is_(False))
        )
        reminders = list(result.scalars().all())

    if not reminders:
        return

    overdue = 0
    scheduled = 0
    for reminder in reminders:
        if reminder.recurrence:
            # Recurring — always schedule via cron
            _schedule_reminder(reminder)
            scheduled += 1
        elif reminder.remind_at <= now:
            # Overdue one-shot — deliver immediately
            try:
                await _deliver_reminder(reminder.id)
                overdue += 1
            except Exception:
                logger.exception("Failed to deliver overdue reminder %s", reminder.id)
        else:
            _schedule_reminder(reminder)
            scheduled += 1

    logger.info(
        "Reloaded reminders: %d scheduled, %d overdue delivered", scheduled, overdue
    )
