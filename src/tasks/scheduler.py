"""Scheduler integration for periodic scheduled tasks."""

import logging
import random
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler

from src.tasks.config import TaskConfig

logger = logging.getLogger(__name__)

# Stagger startup: spread first runs across this window.
# Starts after monitors to avoid LLM contention.
_STAGGER_WINDOW = 30 * 60  # 30 minutes
_STAGGER_MIN = 5 * 60  # 5 minutes minimum delay


def schedule_tasks(
    scheduler: BackgroundScheduler,
    configs: list[TaskConfig],
) -> None:
    """Register periodic jobs for each active task, staggered."""
    active = [c for c in configs if not c.is_paused]
    if not active:
        return

    for config in active:
        delay = _STAGGER_MIN + random.randint(0, _STAGGER_WINDOW)
        _add_task_job(scheduler, config, delay_seconds=delay)


def _add_task_job(
    scheduler: BackgroundScheduler, config: TaskConfig, delay_seconds: int = 120
) -> None:
    job_id = f"task_{config.name}"
    next_run = datetime.now(timezone.utc) + timedelta(seconds=delay_seconds)

    if config.schedule_type == "cron":
        scheduler.add_job(
            _run_task,
            "cron",
            **config.schedule_params,
            args=[config],
            id=job_id,
            next_run_time=next_run,
            replace_existing=True,
        )
    else:
        scheduler.add_job(
            _run_task,
            "interval",
            **config.schedule_params,
            args=[config],
            id=job_id,
            next_run_time=next_run,
            replace_existing=True,
        )

    logger.info(
        "Scheduled task: '%s' %s (first run in ~%d s)",
        config.name, config.schedule_raw, delay_seconds,
    )


def add_task_to_scheduler(scheduler: BackgroundScheduler, config: TaskConfig) -> None:
    """Add a single task to the running scheduler."""
    _add_task_job(scheduler, config, delay_seconds=10)


def remove_task_from_scheduler(scheduler: BackgroundScheduler, name: str) -> None:
    """Remove a task from the running scheduler."""
    job_id = f"task_{name}"
    try:
        scheduler.remove_job(job_id)
        logger.info("Removed task job: %s", name)
    except Exception:
        logger.debug("Task job not found for removal: %s", name)


def _run_task(config: TaskConfig) -> None:
    """Task wrapper that bridges async into the scheduler's sync context."""
    from src.async_loop import run_async
    from src.slack.app import get_slack_client
    from src.tasks.pipeline import run_task

    try:
        slack_client = get_slack_client()
        result = run_async(run_task(config, slack_client))
        logger.info(
            "Scheduled task '%s' complete: status=%s, alerted=%s",
            config.name, result.status, result.alerted,
        )
    except Exception:
        logger.exception("Scheduled task failed for '%s'", config.name)
