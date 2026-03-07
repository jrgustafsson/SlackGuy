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


async def _fetch_weekly_prs(project_filter: str | None = None) -> str:
    """Fetch merged PRs from the past week. Optionally filter to a single project."""
    from src.devops import get_config
    from src.devops.client import DevOpsClient

    config = get_config()
    if not config:
        return "No Azure DevOps configured."

    # Resolve project filter (alias or real name)
    if project_filter:
        resolved = config.resolve_project(project_filter)
        if resolved:
            projects_to_query = [resolved]
        else:
            return f"Unknown project '{project_filter}'."
    else:
        projects_to_query = config.projects

    one_week_ago = datetime.now(timezone.utc) - timedelta(days=7)
    client = DevOpsClient(config)
    try:
        await client.authenticate()
        lines = []
        for project in projects_to_query:
            prs = await client.get_completed_pull_requests(project, top=100)
            # Filter to PRs closed within the last 7 days
            recent = [
                pr for pr in prs
                if pr.get("closedDate", "") >= one_week_ago.strftime("%Y-%m-%dT%H:%M:%S")
            ]
            if not recent:
                continue
            display = config.display_name(project)
            header = f"{display} ({project})" if display != project else project
            lines.append(f"*{header}* ({len(recent)} merged):")
            for pr in recent:
                title = pr.get("title", "Untitled")
                author = pr.get("createdBy", {}).get("displayName", "?")
                source = pr.get("sourceRefName", "").replace("refs/heads/", "")
                target = pr.get("targetRefName", "").replace("refs/heads/", "")
                lines.append(f"  - {title} by {author} [{source} → {target}]")
        return "\n".join(lines) if lines else "No merged PRs this week."
    except Exception:
        logger.warning("Could not fetch DevOps PRs for digest", exc_info=True)
        return "Could not fetch DevOps data."
    finally:
        await client.close()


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

    pr_summary = await _fetch_weekly_prs()
    has_prs = not pr_summary.startswith("No ") and not pr_summary.startswith("Could not")

    if not learnings and not has_prs:
        logger.info("No new learnings or PRs this week. Skipping digest.")
        return

    entities = await get_recent_entities(days=7)
    entity_names = [e["name"] for e in entities]

    learnings_text = "\n".join(
        f"- [{lr.author_name or lr.author_id}]: {lr.original_text[:200]}" for lr in learnings
    ) if learnings else "No new learnings this week."

    # Cap input size to avoid huge prompts
    if len(pr_summary) > 15000:
        pr_summary = pr_summary[:15000] + "\n... (truncated)"
    if len(learnings_text) > 10000:
        learnings_text = learnings_text[:10000] + "\n... (truncated)"

    digest_text = chat(
        DIGEST_PROMPT.format(
            pr_summary=pr_summary,
            count=len(learnings),
            learnings=learnings_text,
            entities=", ".join(entity_names) if entity_names else "none",
        ),
        system=DIGEST_SYSTEM,
        model=settings.synthesis_model,
        max_tokens=1500,
    )

    pr_count = pr_summary.count("  - ") if has_prs else 0
    title = f"Weekly Progress ({len(learnings)} learnings, {pr_count} merged PRs)"

    slack = WebClient(token=settings.slack_bot_token)
    slack.chat_postMessage(
        channel=settings.digest_channel_id,
        blocks=digest_blocks(digest_text, len(learnings), pr_count),
        text=title,
    )
    logger.info("Weekly digest posted to %s", settings.digest_channel_id)
