import asyncio
import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler

from src.config import settings
from src.db.database import async_session
from src.db.models import Learning
from src.graph.queries import get_recent_entities
from src.llm.client import chat
from src.llm.prompts import DIGEST_PROMPT, DIGEST_SYSTEM
from src.slack.formatters import digest_blocks

logger = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None


def get_scheduler() -> BackgroundScheduler | None:
    return _scheduler


def start_scheduler() -> BackgroundScheduler:
    global _scheduler
    scheduler = BackgroundScheduler()
    _scheduler = scheduler

    if settings.digest_channel_id:
        scheduler.add_job(
            weekly_digest,
            "cron",
            day_of_week=settings.digest_cron_day,
            hour=settings.digest_cron_hour,
            id="weekly_digest",
        )
        logger.info(
            "Weekly digest scheduled: %s at %02d:00",
            settings.digest_cron_day,
            settings.digest_cron_hour,
        )

    scheduler.start()
    return scheduler


def weekly_digest():
    from src.async_loop import run_async
    try:
        run_async(_weekly_digest_async())
    except Exception:
        logger.exception("Failed to generate weekly digest")


async def _weekly_digest_async():
    from slack_sdk import WebClient
    from sqlalchemy import select

    one_week_ago = datetime.now(timezone.utc) - timedelta(days=7)

    async with async_session() as session:
        result = await session.execute(
            select(Learning)
            .where(Learning.is_deleted == False, Learning.created_at >= one_week_ago)
            .order_by(Learning.created_at.desc())
        )
        learnings = list(result.scalars().all())

    if not learnings:
        logger.info("No new learnings this week. Skipping digest.")
        return

    entities = await get_recent_entities(days=7)
    entity_names = [e["name"] for e in entities]

    learnings_text = "\n".join(
        f"- [{lr.author_name or lr.author_id}]: {lr.original_text}" for lr in learnings
    )

    digest_text = chat(
        DIGEST_PROMPT.format(
            count=len(learnings),
            learnings=learnings_text,
            entities=", ".join(entity_names) if entity_names else "none",
        ),
        system=DIGEST_SYSTEM,
        model=settings.synthesis_model,
        max_tokens=2000,
    )

    client = WebClient(token=settings.slack_bot_token)
    client.chat_postMessage(
        channel=settings.digest_channel_id,
        blocks=digest_blocks(digest_text, len(learnings)),
        text=f"Weekly Knowledge Digest - {len(learnings)} new learnings",
    )
    logger.info("Weekly digest posted to %s", settings.digest_channel_id)
