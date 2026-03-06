import logging
import re
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from src.config import settings
from src.db.database import async_session
from src.db.models import Reminder

logger = logging.getLogger(__name__)

# "in 5 min", "in 2 hours", "in 3 days", "in 1 week"
_TIME_RE = re.compile(
    r"\bin\s+(\d+)\s*(m(?:in(?:ute)?s?)?|h(?:(?:ou)?rs?)?|d(?:ays?)?|w(?:eeks?)?)\b",
    re.IGNORECASE,
)
_TOMORROW_RE = re.compile(r"\btomorrow\b", re.IGNORECASE)
_NEXT_WEEK_RE = re.compile(r"\bnext\s+week\b", re.IGNORECASE)

# Noise words between "remind me" and the actual reminder text
_PREFIX_NOISE = re.compile(r"^(to|about|that)\s+", re.IGNORECASE)


def parse_reminder(text: str) -> tuple[timedelta | None, str]:
    """Parse time expression and reminder text. Returns (delay, cleaned_text)."""
    delay = None
    cleaned = text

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

    # Clean up leftover whitespace and noise words
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = _PREFIX_NOISE.sub("", cleaned).strip()

    return delay, cleaned


async def create_reminder(
    user_id: str,
    reminder_text: str,
    delay: timedelta,
    channel_id: str | None = None,
    thread_ts: str | None = None,
    source_url: str | None = None,
) -> Reminder:
    """Store a reminder in the database and schedule it."""
    remind_at = datetime.now(timezone.utc) + delay
    reminder = Reminder(
        id=uuid.uuid4(),
        user_id=user_id,
        channel_id=channel_id,
        thread_ts=thread_ts,
        reminder_text=reminder_text,
        source_url=source_url,
        remind_at=remind_at,
    )

    async with async_session() as session:
        session.add(reminder)
        await session.commit()
        await session.refresh(reminder)

    _schedule_reminder(reminder)
    logger.info("Reminder %s scheduled for %s", reminder.id, remind_at)
    return reminder


def _schedule_reminder(reminder: Reminder):
    """Add a one-shot APScheduler job for this reminder."""
    from src.scheduler.jobs import get_scheduler

    scheduler = get_scheduler()
    if scheduler is None:
        logger.warning("Scheduler not available, reminder %s won't fire", reminder.id)
        return

    scheduler.add_job(
        _deliver_reminder_sync,
        "date",
        run_date=reminder.remind_at,
        args=[str(reminder.id)],
        id=f"reminder_{reminder.id}",
        replace_existing=True,
    )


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

        client.chat_postMessage(channel=reminder.user_id, text=text)

        reminder.is_delivered = True
        await session.commit()

    logger.info("Reminder %s delivered to %s", reminder_id, reminder.user_id)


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
        if reminder.remind_at <= now:
            # Overdue — deliver immediately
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
