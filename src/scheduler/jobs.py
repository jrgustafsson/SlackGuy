import asyncio
import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler

from src.config import settings
from src.db.database import async_session
from src.db.models import Learning
from src.graph.queries import get_recent_entities
from src.llm.client import achat
from src.llm.prompts import DIGEST_PROMPT, DIGEST_SYSTEM
from src.slack.formatters import digest_blocks

logger = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None


def get_scheduler() -> BackgroundScheduler | None:
    return _scheduler


def _parse_project_channels() -> dict[str, str]:
    """Parse DIGEST_PROJECT_CHANNELS='Oxiom:C0123,Cloo:C0456' into {alias: channel_id}."""
    raw = settings.digest_project_channels
    if not raw:
        return {}
    result = {}
    for pair in raw.split(","):
        pair = pair.strip()
        if ":" in pair:
            name, channel = pair.split(":", 1)
            name, channel = name.strip(), channel.strip()
            if name and channel:
                result[name] = channel
    return result


def start_scheduler() -> BackgroundScheduler:
    global _scheduler
    tz = ZoneInfo(settings.bot_timezone)
    scheduler = BackgroundScheduler(timezone=tz)
    _scheduler = scheduler
    logger.info("Scheduler timezone: %s", tz)

    has_digest = False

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
        has_digest = True

    project_channels = _parse_project_channels()
    logger.info(
        "Project channels parsed: %s (raw: %r)",
        project_channels, settings.digest_project_channels[:80] if settings.digest_project_channels else "",
    )
    if project_channels:
        scheduler.add_job(
            weekly_project_digests,
            "cron",
            day_of_week=settings.digest_cron_day,
            hour=settings.digest_cron_hour,
            minute=5,  # 5 min after the global digest
            id="weekly_project_digests",
        )
        logger.info(
            "Per-project digests scheduled for %d projects: %s",
            len(project_channels), list(project_channels.keys()),
        )
        has_digest = True

    if project_channels:
        scheduler.add_job(
            pr_review_nudge,
            "cron",
            day_of_week=settings.pr_nudge_day,
            hour=settings.pr_nudge_hour,
            minute=settings.pr_nudge_minute,
            id="pr_review_nudge",
        )
        logger.info(
            "PR review nudge scheduled: %s at %02d:%02d for %s",
            settings.pr_nudge_day, settings.pr_nudge_hour, settings.pr_nudge_minute,
            list(project_channels.keys()),
        )

    scheduler.start()
    return scheduler


def weekly_digest():
    from src.async_loop import run_async
    try:
        run_async(_weekly_digest_async())
    except Exception:
        logger.exception("Failed to generate weekly digest")


def pr_review_nudge():
    from src.async_loop import run_async
    logger.info("PR review nudge job triggered by scheduler")
    try:
        run_async(_pr_review_nudge_async())
    except Exception:
        logger.exception("Failed to post PR review nudge")


def weekly_project_digests():
    from src.async_loop import run_async
    try:
        run_async(_weekly_project_digests_async())
    except Exception:
        logger.exception("Failed to generate per-project digests")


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
            cutoff = one_week_ago.strftime("%Y-%m-%dT%H:%M:%S")
            recent = [
                pr for pr in prs
                if pr.get("closedDate", "") >= cutoff
            ]
            logger.info(
                "Digest PRs for %s: %d from API, %d within last 7 days (cutoff %s)",
                project, len(prs), len(recent), cutoff,
            )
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


async def _generate_digest(project_filter: str | None = None) -> tuple[str, int, int] | None:
    """Generate digest text. Returns (text, learning_count, pr_count) or None if nothing to report."""
    from sqlalchemy import or_, select

    one_week_ago = datetime.now(timezone.utc) - timedelta(days=7)

    # Build project search terms for filtering learnings
    project_search_terms: list[str] = []
    if project_filter:
        from src.devops import get_config as get_devops_config
        devops_config = get_devops_config()
        if devops_config:
            resolved = devops_config.resolve_project(project_filter)
            if resolved:
                project_search_terms.append(resolved)
                # Add URL-encoded variant for source_url matching
                if " " in resolved:
                    project_search_terms.append(resolved.replace(" ", "%20"))
                # Add all aliases that map to this project (skip short ones)
                for alias, devops_name in devops_config.project_aliases.items():
                    if devops_name.lower() == resolved.lower() and len(alias) >= 4:
                        project_search_terms.append(alias)

    async with async_session() as session:
        query = (
            select(Learning)
            .where(Learning.is_deleted == False, Learning.created_at >= one_week_ago)
            .order_by(Learning.created_at.desc())
        )
        if project_search_terms:
            conditions = []
            for term in project_search_terms:
                pattern = f"%{term}%"
                conditions.append(Learning.original_text.ilike(pattern))
                conditions.append(Learning.author_name.ilike(pattern))
                conditions.append(Learning.source_url.ilike(pattern))
            query = query.where(or_(*conditions))
        result = await session.execute(query)
        learnings = list(result.scalars().all())

    pr_summary = await _fetch_weekly_prs(project_filter)
    has_prs = not pr_summary.startswith("No ") and not pr_summary.startswith("Could not") and not pr_summary.startswith("Unknown")

    if not learnings and not has_prs:
        return None

    entity_names = []
    try:
        entities = await get_recent_entities(days=7)
        entity_names = [e["name"] for e in entities]
    except Exception:
        logger.debug("Could not fetch recent entities for digest")

    learnings_text = "\n".join(
        f"- [{lr.author_name or lr.author_id}]: {lr.original_text[:200]}" for lr in learnings
    ) if learnings else "No new learnings this week."

    # Fetch goal progress for digest
    goals_text = "No active sprint goals."
    try:
        from src.knowledge.goals import get_epic_progress
        from src.devops import get_config as get_devops_config
        from src.devops.client import DevOpsClient as DevOpsClientCls

        devops_config = get_devops_config()
        if devops_config:
            if project_filter:
                resolved_gp = devops_config.resolve_project(project_filter)
                goal_projects = [resolved_gp] if resolved_gp else []
            else:
                goal_projects = devops_config.projects
            devops_client = DevOpsClientCls(devops_config)
            await devops_client.authenticate()
            try:
                goal_lines = []
                for gp in goal_projects:
                    resolved = devops_config.resolve_project(gp) or gp
                    epics = await get_epic_progress(resolved, devops_client, devops_config)
                    for ep in epics:
                        pct = round(100 * ep.done_items / ep.total_items) if ep.total_items else 0
                        goal_lines.append(
                            f"- {ep.title}: {ep.done_items}/{ep.total_items} ({pct}%)"
                        )
                if goal_lines:
                    goals_text = "\n".join(goal_lines)
            finally:
                await devops_client.close()
    except Exception:
        logger.debug("Could not fetch goal progress for digest", exc_info=True)

    # For per-project digests, skip if there's nothing project-specific
    # (don't post unrelated global learnings to a project channel)
    has_goals = goals_text != "No active sprint goals."
    if project_filter and not has_prs and not has_goals:
        return None

    # Cap input size to avoid huge prompts
    if len(pr_summary) > 15000:
        pr_summary = pr_summary[:15000] + "\n... (truncated)"
    if len(learnings_text) > 10000:
        learnings_text = learnings_text[:10000] + "\n... (truncated)"

    digest_text = await achat(
        prompt=DIGEST_PROMPT.format(
            pr_summary=pr_summary,
            count=len(learnings),
            learnings=learnings_text,
            entities=", ".join(entity_names) if entity_names else "none",
            goals=goals_text,
        ),
        system=DIGEST_SYSTEM,
        model=settings.synthesis_model,
        max_tokens=1500,
        operation="digest",
    )

    pr_count = pr_summary.count("  - ") if has_prs else 0
    return digest_text, len(learnings), pr_count


async def _weekly_digest_async():
    from slack_sdk import WebClient

    result = await _generate_digest()
    if not result:
        logger.info("No new learnings or PRs this week. Skipping digest.")
        return

    digest_text, learning_count, pr_count = result
    slack = WebClient(token=settings.slack_bot_token)
    slack.chat_postMessage(
        channel=settings.digest_channel_id,
        blocks=digest_blocks(digest_text, learning_count, pr_count),
        text=f"Weekly Progress ({learning_count} learnings, {pr_count} merged PRs)",
    )
    logger.info("Weekly digest posted to %s", settings.digest_channel_id)


async def _weekly_project_digests_async():
    from slack_sdk import WebClient

    project_channels = _parse_project_channels()
    if not project_channels:
        return

    slack = WebClient(token=settings.slack_bot_token)

    for project_name, channel_id in project_channels.items():
        try:
            result = await _generate_digest(project_filter=project_name)
            if not result:
                logger.info("No digest data for project '%s', skipping", project_name)
                continue

            digest_text, learning_count, pr_count = result
            slack.chat_postMessage(
                channel=channel_id,
                blocks=digest_blocks(digest_text, learning_count, pr_count),
                text=f"Weekly Progress — {project_name} ({pr_count} merged PRs)",
            )
            logger.info("Project digest for '%s' posted to %s", project_name, channel_id)
        except Exception:
            logger.exception("Failed to post digest for project '%s'", project_name)


async def _pr_review_nudge_async():
    from slack_sdk import WebClient
    from src.devops import get_config
    from src.devops.client import DevOpsClient
    from src.slack.formatters import pr_nudge_blocks

    project_channels = _parse_project_channels()
    if not project_channels:
        return

    config = get_config()
    if not config:
        logger.info("PR nudge: Azure DevOps not configured, skipping")
        return

    client = DevOpsClient(config)
    try:
        await client.authenticate()
        slack = WebClient(token=settings.slack_bot_token)

        for project_name, channel_id in project_channels.items():
            try:
                # Resolve alias to real project name
                resolved = config.resolve_project(project_name)
                if not resolved:
                    logger.warning("PR nudge: unknown project '%s', skipping", project_name)
                    continue

                prs = await client.get_pull_requests(resolved, status="active")
                # Exclude drafts and PRs younger than the cutoff (default 48h)
                cutoff = datetime.now(timezone.utc) - timedelta(
                    hours=settings.pr_nudge_min_age_hours
                )
                prs = [
                    pr for pr in prs
                    if not pr.get("isDraft", False)
                    and pr.get("creationDate", "") < cutoff.strftime("%Y-%m-%dT%H:%M:%S")
                ]
                if not prs:
                    logger.info("PR nudge: no open PRs for '%s'", project_name)
                    continue

                display = config.display_name(resolved)
                blocks = pr_nudge_blocks(prs, display)
                slack.chat_postMessage(
                    channel=channel_id,
                    blocks=blocks,
                    text=f"{len(prs)} open PRs in {display} awaiting review",
                )
                logger.info(
                    "PR nudge: %d open PRs for '%s' posted to %s",
                    len(prs), project_name, channel_id,
                )
            except Exception:
                logger.exception("PR nudge failed for project '%s'", project_name)
    finally:
        await client.close()
