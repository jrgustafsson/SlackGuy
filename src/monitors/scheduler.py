"""Scheduler integration for periodic monitor checks."""

import logging
import random
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler

from src.monitors.config import MonitorConfig

logger = logging.getLogger(__name__)

# Stagger startup: spread first runs across this window.
# Minimum delay avoids overlap with connector/wiki/repo syncs which
# also make heavy LLM calls via Graphiti during the first few minutes.
_STAGGER_WINDOW = 30 * 60  # 30 minutes in seconds
_STAGGER_MIN = 3 * 60  # 3 minutes minimum delay before first check


def schedule_monitor_checks(
    scheduler: BackgroundScheduler,
    configs: list[MonitorConfig],
) -> None:
    """Register periodic check jobs for each active monitor, staggered."""
    active = [c for c in configs if not c.is_paused]
    if not active:
        return

    # Randomly distribute first runs across a 30-minute window
    for config in active:
        delay = _STAGGER_MIN + random.randint(0, _STAGGER_WINDOW)
        _add_monitor_job(scheduler, config, delay_seconds=delay)


def _add_monitor_job(
    scheduler: BackgroundScheduler, config: MonitorConfig, delay_seconds: int = 120
) -> None:
    job_id = f"monitor_{config.name}"
    scheduler.add_job(
        _run_check,
        "interval",
        hours=config.check_interval_hours,
        args=[config],
        id=job_id,
        next_run_time=datetime.now(timezone.utc) + timedelta(seconds=delay_seconds),
        replace_existing=True,
    )
    logger.info(
        "Scheduled monitor: '%s' every %d hour(s) (first run in ~%d s)",
        config.name, config.check_interval_hours, delay_seconds,
    )


def add_monitor_to_scheduler(scheduler: BackgroundScheduler, config: MonitorConfig) -> None:
    """Add a single monitor to the running scheduler."""
    _add_monitor_job(scheduler, config, delay_seconds=10)


def remove_monitor_from_scheduler(scheduler: BackgroundScheduler, name: str) -> None:
    """Remove a monitor from the running scheduler."""
    job_id = f"monitor_{name}"
    try:
        scheduler.remove_job(job_id)
        logger.info("Removed monitor job: %s", name)
    except Exception:
        logger.debug("Monitor job not found for removal: %s", name)


def _run_check(config: MonitorConfig) -> None:
    """Check wrapper that bridges async into the scheduler's sync context."""
    from src.async_loop import run_async
    from src.monitors.pipeline import run_monitor_check
    from src.slack.app import get_slack_client

    try:
        slack_client = get_slack_client()
        result = run_async(run_monitor_check(config, slack_client))
        logger.info(
            "Scheduled monitor check for '%s' complete: fetched=%d new=%d processed=%d",
            config.name, result.fetched, result.new, result.processed,
        )
    except Exception:
        logger.exception("Scheduled monitor check failed for '%s'", config.name)
