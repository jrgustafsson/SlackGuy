import logging

from src.async_loop import get_loop, run_async, shutdown_loop
from src.config import settings
from src.db.database import init_db
from src.graph.client import init_graphiti, close_graphiti
from src.scheduler.jobs import start_scheduler
from src.slack.app import create_slack_app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def _async_init():
    logger.info("Initializing database...")
    await init_db()
    logger.info("Initializing Graphiti knowledge graph...")
    await init_graphiti()


def main():
    logger.info("Starting KnowledgeBase bot...")

    # Start the shared async event loop and run init on it
    get_loop()
    run_async(_async_init())

    scheduler = start_scheduler()
    logger.info("Scheduler started.")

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
