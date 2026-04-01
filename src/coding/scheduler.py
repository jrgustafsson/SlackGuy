"""Scheduler integration for periodic coding task polling."""

import logging
import random
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.background import BackgroundScheduler

from src.coding.config import CodingTaskConfig
from src.config import settings

logger = logging.getLogger(__name__)

_STAGGER_WINDOW = 30 * 60  # 30 minutes
_STAGGER_MIN = 10 * 60  # 10 minutes minimum delay


def schedule_coding_tasks(
    scheduler: BackgroundScheduler,
    configs: list[CodingTaskConfig],
) -> None:
    """Register periodic jobs for each active coding task, staggered."""
    active = [c for c in configs if not c.is_paused]
    if not active:
        return

    for config in active:
        delay = _STAGGER_MIN + random.randint(0, _STAGGER_WINDOW)
        _add_coding_job(scheduler, config, delay_seconds=delay)


def _add_coding_job(
    scheduler: BackgroundScheduler, config: CodingTaskConfig, delay_seconds: int = 120
) -> None:
    job_id = f"coding_{config.name}"
    next_run = datetime.now(timezone.utc) + timedelta(seconds=delay_seconds)

    if config.schedule_type == "cron":
        scheduler.add_job(
            _run_coding_task,
            "cron",
            **config.schedule_params,
            args=[config],
            id=job_id,
            next_run_time=next_run,
            replace_existing=True,
        )
    else:
        scheduler.add_job(
            _run_coding_task,
            "interval",
            **config.schedule_params,
            args=[config],
            id=job_id,
            next_run_time=next_run,
            replace_existing=True,
        )

    logger.info(
        "Scheduled coding task: '%s' %s (first run in ~%d s)",
        config.name, config.schedule_raw, delay_seconds,
    )


def add_coding_task_to_scheduler(scheduler: BackgroundScheduler, config: CodingTaskConfig) -> None:
    """Add a single coding task to the running scheduler."""
    _add_coding_job(scheduler, config, delay_seconds=10)


def remove_coding_task_from_scheduler(scheduler: BackgroundScheduler, name: str) -> None:
    """Remove a coding task from the running scheduler."""
    job_id = f"coding_{name}"
    try:
        scheduler.remove_job(job_id)
        logger.info("Removed coding task job: %s", name)
    except Exception:
        logger.debug("Coding task job not found for removal: %s", name)


def schedule_pr_review(scheduler: BackgroundScheduler) -> None:
    """Register the periodic PR review comment check job."""
    if not settings.coding_pr_review_enabled:
        logger.info("PR review disabled (coding_pr_review_enabled=False)")
        return

    interval = settings.coding_pr_review_interval_minutes
    scheduler.add_job(
        _run_pr_review,
        "interval",
        minutes=interval,
        id="coding_pr_review",
        next_run_time=datetime.now(timezone.utc) + timedelta(minutes=5),
        replace_existing=True,
    )
    logger.info("Scheduled PR review check (every %d min)", interval)


def schedule_session_cleanup(scheduler: BackgroundScheduler) -> None:
    """Register hourly cleanup job for stale interactive coding sessions."""
    scheduler.add_job(
        _run_session_cleanup,
        "interval",
        hours=1,
        id="coding_session_cleanup",
        replace_existing=True,
    )
    logger.info("Scheduled coding session cleanup (hourly)")


def _run_coding_task(config: CodingTaskConfig) -> None:
    """Task wrapper that bridges async into the scheduler's sync context."""
    from src.async_loop import run_async
    from src.slack.app import get_slack_client
    from src.coding.pipeline import run_coding_pipeline

    try:
        slack_client = get_slack_client()
        results = run_async(run_coding_pipeline(config, slack_client))
        for result in results:
            logger.info(
                "Coding task '%s' WI#%d: status=%s, files=%d",
                config.name, result.work_item_id, result.status, result.files_changed,
            )
    except Exception:
        logger.exception("Coding task failed for '%s'", config.name)


def _run_pr_review() -> None:
    """Sync wrapper for PR review cycle."""
    from src.async_loop import run_async
    from src.coding.pr_review import run_pr_review_cycle
    from src.slack.app import get_slack_client

    try:
        slack_client = get_slack_client()
        results = run_async(run_pr_review_cycle(slack_client))
        for r in results:
            if r.comments_addressed:
                logger.info(
                    "PR review: PR#%d in %s/%s — addressed %d comment(s), %d files changed",
                    r.pr_id, r.project, r.repo, r.comments_addressed, r.files_changed,
                )
    except Exception:
        logger.exception("PR review cycle failed")


def _run_session_cleanup() -> None:
    """Cleanup wrapper for stale sessions."""
    from src.async_loop import run_async
    from src.coding.cleanup import cleanup_stale_sessions

    try:
        cleaned = run_async(cleanup_stale_sessions())
        if cleaned:
            logger.info("Cleaned up %d stale coding session(s)", cleaned)
    except Exception:
        logger.exception("Session cleanup failed")
