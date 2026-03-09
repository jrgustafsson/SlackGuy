"""Scheduler integration for periodic connector sync."""

import logging

from apscheduler.schedulers.background import BackgroundScheduler

from src.connectors.config import ConnectorConfig

logger = logging.getLogger(__name__)


def schedule_connector_syncs(
    scheduler: BackgroundScheduler,
    configs: list[ConnectorConfig],
) -> None:
    """Register periodic sync jobs for each connector.

    The first sync runs ~2 min after boot so the bot is responsive immediately.
    Subsequent syncs follow the configured interval.
    """
    from datetime import datetime, timedelta, timezone

    for config in configs:
        job_id = f"connector_sync_{config.name}"
        scheduler.add_job(
            _run_sync,
            "interval",
            hours=config.sync_interval_hours,
            args=[config],
            id=job_id,
            next_run_time=datetime.now(timezone.utc) + timedelta(minutes=2),
        )
        logger.info(
            "Scheduled connector sync: '%s' every %d hour(s) (first run in ~2 min)",
            config.name, config.sync_interval_hours,
        )


def _run_sync(config: ConnectorConfig) -> None:
    """Sync wrapper that bridges async into the scheduler's sync context."""
    from src.async_loop import run_async
    from src.connectors.sync import sync_connector

    try:
        count = run_async(sync_connector(config))
        logger.info("Scheduled sync for '%s' complete: %d documents", config.name, count)
    except Exception:
        logger.exception("Scheduled sync failed for connector '%s'", config.name)


