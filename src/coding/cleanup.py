"""Stale interactive coding session cleanup."""

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from src.coding.git_ops import cleanup_worktree
from src.config import settings
from src.db.database import async_session
from src.db.models import CodingRun

logger = logging.getLogger(__name__)


async def cleanup_stale_sessions(
    max_idle_hours: int | None = None,
) -> int:
    """Find sessions idle > N hours, clean up worktrees, notify Slack.

    Returns the number of sessions cleaned up.
    """
    if max_idle_hours is None:
        max_idle_hours = settings.coding_session_timeout_hours

    cutoff = datetime.now(timezone.utc) - timedelta(hours=max_idle_hours)

    async with async_session() as session:
        stmt = (
            select(CodingRun)
            .where(
                CodingRun.conversation_state == "waiting_for_reply",
                CodingRun.last_activity_at < cutoff,
            )
        )
        result = await session.execute(stmt)
        stale_runs = list(result.scalars().all())

    if not stale_runs:
        return 0

    logger.info("Found %d stale coding session(s) (idle > %dh)", len(stale_runs), max_idle_hours)
    cleaned = 0

    for run in stale_runs:
        try:
            # Cleanup worktree
            if run.worktree_path and run.branch_name:
                wt = run.worktree_path
                repo_dir = wt.rsplit("/.worktrees/", 1)[0] if "/.worktrees/" in wt.replace("\\", "/") else wt
                try:
                    await cleanup_worktree(repo_dir, run.branch_name)
                except Exception:
                    logger.warning("Failed to cleanup worktree for stale session WI#%d", run.work_item_id)

            # Reset WI state
            try:
                from src.devops import get_config as get_devops_config
                from src.devops.client import DevOpsClient

                devops_config = get_devops_config()
                if devops_config and run.project:
                    client = DevOpsClient(devops_config)
                    await client.authenticate()
                    try:
                        pickup_state = settings.coding_wi_pickup_states.split(",")[0].strip()
                        await client.update_work_item(
                            run.project, run.work_item_id,
                            fields={"System.State": pickup_state},
                            comment=f"Coding session timed out after {max_idle_hours}h of inactivity.",
                        )
                    finally:
                        await client.close()
            except Exception:
                logger.warning("Could not reset WI #%d state after timeout", run.work_item_id)

            # Notify Slack
            if run.slack_channel_id and run.slack_thread_ts:
                try:
                    from src.slack.app import get_slack_client
                    slack = get_slack_client()
                    if slack:
                        slack.chat_postMessage(
                            channel=run.slack_channel_id,
                            thread_ts=run.slack_thread_ts,
                            text=(
                                f":hourglass: Session timed out after {max_idle_hours}h of inactivity "
                                f"for WI#{run.work_item_id} {run.work_item_title or ''}.\n"
                                "Use `code run <name> #WI --interactive` to start again."
                            ),
                        )
                except Exception:
                    logger.debug("Failed to notify Slack about stale session")

            # Update DB
            now = datetime.now(timezone.utc)
            async with async_session() as session:
                stmt = select(CodingRun).where(CodingRun.id == run.id)
                result = await session.execute(stmt)
                db_run = result.scalars().first()
                if db_run:
                    db_run.conversation_state = "timed_out"
                    db_run.status = "timed_out"
                    db_run.last_activity_at = now
                    await session.commit()

            cleaned += 1
            logger.info("Cleaned up stale session: WI#%d (task=%s)", run.work_item_id, run.task_name)

        except Exception:
            logger.exception("Error cleaning up stale session WI#%d", run.work_item_id)

    return cleaned
