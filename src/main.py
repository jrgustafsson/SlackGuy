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

    # Start the shared async event loop and run init on it
    get_loop()
    run_async(_async_init())

    # Load document source connectors (SharePoint, etc.)
    connector_configs = load_connector_configs(settings.connector_config_path)
    set_connector_configs(connector_configs)

    scheduler = start_scheduler()

    # Schedule periodic connector syncs
    if connector_configs:
        from src.connectors.scheduler import schedule_connector_syncs, run_initial_sync

        schedule_connector_syncs(scheduler, connector_configs)
        run_initial_sync(connector_configs)

    logger.info("Scheduler started.")

    run_async(_reload_reminders())

    app, handler = create_slack_app()
    logger.info("Slack bot is running (Socket Mode). Press Ctrl+C to stop.")

    try:
        handler.start()
    except KeyboardInterrupt:
        logger.info("Shutting down...")
    finally:
        scheduler.shutdown(wait=False)
        run_async(close_engines())
        run_async(close_graphiti())
        shutdown_loop()
        logger.info("Shutdown complete.")


if __name__ == "__main__":
    main()
