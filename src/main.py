import logging
import os
from logging.handlers import RotatingFileHandler

from src.async_loop import get_loop, run_async, shutdown_loop
from src.config import settings
from src.db.database import init_db
from src.graph.client import init_graphiti, close_graphiti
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


async def _reload_reminders():
    from src.knowledge.reminders import reload_pending_reminders

    logger.info("Reloading pending reminders...")
    await reload_pending_reminders()


def main():
    logger.info("Starting KnowledgeBase bot...")

    # Start the shared async event loop and run init on it
    get_loop()
    run_async(_async_init())

    scheduler = start_scheduler()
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
        run_async(close_graphiti())
        shutdown_loop()
        logger.info("Shutdown complete.")


if __name__ == "__main__":
    main()
