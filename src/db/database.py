import logging

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.config import settings
from src.db.models import Base

logger = logging.getLogger(__name__)

engine = create_async_engine(settings.database_url, echo=False, pool_pre_ping=True)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # Run pending Alembic migrations for schema changes to existing tables
    _run_migrations()


def _run_migrations():
    """Run pending Alembic migrations using a sync connection."""
    try:
        from alembic import command
        from alembic.config import Config

        alembic_cfg = Config("alembic.ini")
        alembic_cfg.set_main_option("sqlalchemy.url", settings.sync_database_url)
        # Tell env.py to skip fileConfig (which would replace our root logger)
        alembic_cfg.attributes["skip_logging_config"] = True
        command.upgrade(alembic_cfg, "head")
        logger.info("Alembic migrations applied successfully.")
    except Exception:
        logger.exception("Failed to run Alembic migrations — run manually: alembic upgrade head")


async def get_session() -> AsyncSession:
    async with async_session() as session:
        return session
