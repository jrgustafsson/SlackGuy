import logging
import os
from logging.handlers import RotatingFileHandler

from src.async_loop import get_loop, run_async, shutdown_loop
from src.config import settings
from src.db.database import init_db
from src.external_db import set_configs as set_ext_db_configs
from src.external_db.config import load_configs as load_ext_db_configs
from src.external_db.connections import close_engines, init_engines
from src.graph.client import init_graphiti, close_graphiti
from src.connectors import set_configs as set_connector_configs
from src.connectors.config import load_configs as load_connector_configs
from src.scheduler.jobs import start_scheduler
from src.slack.app import create_slack_app

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
LOG_DIR = os.environ.get("LOG_DIR", "/app/logs")

logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
logging.getLogger("neo4j.notifications").setLevel(logging.ERROR)
logging.getLogger("alembic").setLevel(logging.WARNING)
logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
logging.getLogger("google_genai.models").setLevel(logging.WARNING)
logging.getLogger("voyage").setLevel(logging.WARNING)

# Persistent rotating log file (5 x 10 MB = 50 MB max)
os.makedirs(LOG_DIR, exist_ok=True)
_file_handler = RotatingFileHandler(
    os.path.join(LOG_DIR, "bot.log"), maxBytes=10_000_000, backupCount=5
)
_file_handler.setFormatter(logging.Formatter(LOG_FORMAT))
logging.getLogger().addHandler(_file_handler)

logger = logging.getLogger(__name__)


async def _async_init():
    logger.info("Initializing database...")
    await init_db()
    logger.info("Initializing Graphiti knowledge graph...")
    await init_graphiti()

    # Initialize external database connections (silently disabled if config missing)
    logger.info("External DB config path: %s", settings.external_db_config_path)
    configs = load_ext_db_configs(settings.external_db_config_path)
    set_ext_db_configs(configs)
    if configs:
        logger.info("Initializing %d external database connection(s)...", len(configs))
        await init_engines(configs)
    else:
        logger.info("No external databases configured — check config path and EXT_DB_*_URL env vars")


async def _reload_reminders():
    from src.knowledge.reminders import reload_pending_reminders

    logger.info("Reloading pending reminders...")
    await reload_pending_reminders()


def main():
    logger.info("Starting KnowledgeBase bot...")
    logger.info(
        "LLM models — intent: %s, extraction: %s, scoring: %s, synthesis: %s, sql: %s",
        settings.intent_model, settings.extraction_model, settings.scoring_model,
        settings.synthesis_model, settings.sql_model,
    )
    logger.info("Embedding model: %s", settings.embedding_model)

    # Start the shared async event loop and run init on it
    get_loop()
    run_async(_async_init())

    # Load document source connectors (SharePoint, etc.)
    connector_configs = load_connector_configs(settings.connector_config_path)
    set_connector_configs(connector_configs)
    if connector_configs:
        for cc in connector_configs:
            logger.info(
                "Connector loaded: '%s' (type=%s, scope=%s, interval=%dh)",
                cc.name, cc.type, cc.scope, cc.sync_interval_hours,
            )
    else:
        logger.info("No document source connectors configured")

    # Load Azure DevOps configuration
    from src.devops import set_config as set_devops_config
    from src.devops.config import load_config as load_devops_config

    devops_config = load_devops_config()
    if devops_config:
        # Resolve real project names from Azure DevOps API (case-correct)
        from src.devops.client import DevOpsClient

        try:
            devops_client = DevOpsClient(devops_config)
            run_async(devops_client.authenticate())
            remote_projects = run_async(devops_client.list_projects())
            run_async(devops_client.close())

            remote_map = {p["name"].lower(): p["name"] for p in remote_projects}
            resolved = []
            for p in devops_config.projects:
                real_name = remote_map.get(p.lower())
                if real_name:
                    resolved.append(real_name)
                else:
                    logger.warning("Azure DevOps project '%s' not found in org, skipping", p)
            if resolved:
                devops_config.projects = resolved
            else:
                logger.warning("No valid Azure DevOps projects found, disabling DevOps")
                devops_config = None

            # Also resolve alias values to real project names
            if devops_config and devops_config.project_aliases:
                resolved_aliases = {}
                for alias, devops_name in devops_config.project_aliases.items():
                    real_name = remote_map.get(devops_name.lower())
                    if real_name:
                        resolved_aliases[alias] = real_name
                    else:
                        logger.warning(
                            "Azure DevOps alias '%s' -> '%s' not found in org, skipping",
                            alias, devops_name,
                        )
                devops_config.project_aliases = resolved_aliases
        except Exception:
            logger.warning("Could not list Azure DevOps projects, using configured names as-is")

    set_devops_config(devops_config)
    if devops_config:
        logger.info(
            "Azure DevOps loaded: org=%s, projects=%s, wiki_sync=%s",
            devops_config.organization, devops_config.projects, devops_config.sync_wikis,
        )
    else:
        logger.info("Azure DevOps not configured")

    scheduler = start_scheduler()

    # Schedule periodic connector syncs (first run ~2 min after boot)
    if connector_configs:
        from src.connectors.scheduler import schedule_connector_syncs

        schedule_connector_syncs(scheduler, connector_configs)

    # Schedule Azure DevOps wiki sync (first run ~5 min after boot)
    # Staggered well after connector sync to avoid overwhelming Gemini's
    # per-minute token limit — each add_episode fires many parallel LLM calls.
    if devops_config and devops_config.sync_wikis:
        from datetime import datetime, timedelta, timezone
        from src.devops.wiki_sync import sync_wiki
        from src.devops.client import DevOpsClient

        def _run_wiki_sync():
            from src.async_loop import run_async
            try:
                client = DevOpsClient(devops_config)
                run_async(client.authenticate())
                count = run_async(sync_wiki(devops_config, client))
                run_async(client.close())
                logger.info("Scheduled wiki sync complete: %d pages", count)
            except Exception:
                logger.exception("Scheduled wiki sync failed")

        scheduler.add_job(
            _run_wiki_sync,
            "interval",
            hours=devops_config.wiki_sync_interval_hours,
            id="devops_wiki_sync",
            next_run_time=datetime.now(timezone.utc) + timedelta(minutes=5),
        )

    # Schedule Azure DevOps Git repo doc sync (first run ~10 min after boot)
    if devops_config and devops_config.sync_repos:
        from datetime import datetime, timedelta, timezone
        from src.devops.repo_sync import sync_repos
        from src.devops.client import DevOpsClient

        def _run_repo_sync():
            from src.async_loop import run_async
            try:
                client = DevOpsClient(devops_config)
                run_async(client.authenticate())
                count = run_async(sync_repos(devops_config, client))
                run_async(client.close())
                logger.info("Scheduled repo sync complete: %d files", count)
            except Exception:
                logger.exception("Scheduled repo sync failed")

        scheduler.add_job(
            _run_repo_sync,
            "interval",
            hours=devops_config.repo_sync_interval_hours,
            id="devops_repo_sync",
            next_run_time=datetime.now(timezone.utc) + timedelta(minutes=10),
        )
        logger.info(
            "Git repo sync scheduled: %s (every %dh)",
            devops_config.sync_repos, devops_config.repo_sync_interval_hours,
        )

    # Load web monitors from DB and schedule checks
    from src.monitors.config import load_all_monitors
    from src.monitors.scheduler import schedule_monitor_checks

    monitor_configs = run_async(load_all_monitors())
    if monitor_configs:
        schedule_monitor_checks(scheduler, monitor_configs)
        logger.info("Web monitors loaded: %d monitor(s)", len(monitor_configs))
    else:
        logger.info("No web monitors configured")

    # Load scheduled tasks from DB and schedule them
    from src.tasks.config import load_all_tasks
    from src.tasks.scheduler import schedule_tasks

    task_configs = run_async(load_all_tasks())
    if task_configs:
        schedule_tasks(scheduler, task_configs)
        logger.info("Scheduled tasks loaded: %d task(s)", len(task_configs))
    else:
        logger.info("No scheduled tasks configured")

    # Load coding tasks from DB and schedule them
    from src.coding.config import load_all_coding_tasks
    from src.coding.scheduler import schedule_coding_tasks, schedule_pr_review, schedule_session_cleanup

    coding_configs = run_async(load_all_coding_tasks())
    if coding_configs:
        if devops_config:
            schedule_coding_tasks(scheduler, coding_configs)
            logger.info(
                "Coding tasks loaded: %d task(s) (git auth: %s)",
                len(coding_configs), devops_config.auth_method,
            )
        else:
            logger.warning(
                "Coding tasks found (%d) but Azure DevOps not configured",
                len(coding_configs),
            )
    else:
        logger.info("No coding tasks configured")

    # Schedule stale interactive session cleanup (hourly)
    schedule_session_cleanup(scheduler)

    # Schedule PR review comment checker (scans bot PRs for review feedback)
    if coding_configs and devops_config:
        schedule_pr_review(scheduler)

    # Schedule thread watcher (scan channels for valuable threads)
    from datetime import datetime, timedelta, timezone

    def _run_thread_watcher():
        from src.async_loop import run_async
        try:
            from src.slack.app import get_slack_client
            from src.knowledge.thread_watcher import run_thread_watcher, cleanup_old_markers
            slack_client = get_slack_client()
            count = run_async(run_thread_watcher(slack_client))
            run_async(cleanup_old_markers())
            if count:
                logger.info("Thread watcher: %d suggestions posted", count)
        except Exception:
            logger.exception("Thread watcher failed")

    scheduler.add_job(
        _run_thread_watcher,
        "interval",
        hours=2,
        id="thread_watcher",
        next_run_time=datetime.now(timezone.utc) + timedelta(minutes=15),
    )
    logger.info("Thread watcher scheduled (every 2h, first run in 15 min)")

    # Schedule document publishing jobs (auto-refresh + drive sync)
    if settings.publish_drive_id:
        from datetime import datetime, timedelta, timezone
        from src.knowledge.publish import schedule_document_refresh
        from src.connectors.sync import sync_publish_drive

        schedule_document_refresh(scheduler)

        def _run_publish_drive_sync():
            from src.async_loop import run_async
            try:
                count = run_async(sync_publish_drive())
                if count:
                    logger.info("Publish drive sync: %d files ingested", count)
            except Exception:
                logger.exception("Publish drive sync failed")

        scheduler.add_job(
            _run_publish_drive_sync,
            "interval",
            minutes=settings.publish_sync_interval_minutes,
            id="publish_drive_sync",
            next_run_time=datetime.now(timezone.utc) + timedelta(minutes=3),
        )
        logger.info(
            "Document publishing enabled (drive=%s, sync every %dm)",
            settings.publish_drive_id[:20], settings.publish_sync_interval_minutes,
        )
    else:
        logger.info("Document publishing not configured (PUBLISH_DRIVE_ID not set)")

    logger.info("Scheduler started.")

    run_async(_reload_reminders())

    app, handler = create_slack_app()
    logger.info("Slack bot is running (Socket Mode). Press Ctrl+C to stop.")

    try:
        handler.start()
    except KeyboardInterrupt:
        logger.info("Shutting down...")
    except Exception:
        logger.critical("Socket Mode handler crashed — process will exit", exc_info=True)
    finally:
        scheduler.shutdown(wait=False)
        run_async(close_engines())
        run_async(close_graphiti())
        shutdown_loop()
        logger.info("Shutdown complete.")


if __name__ == "__main__":
    main()
