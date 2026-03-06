"""Async engine pool per external database."""

import logging

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from src.external_db.config import ExternalDbConfig

logger = logging.getLogger(__name__)

_engines: dict[str, AsyncEngine] = {}


async def init_engines(configs: list[ExternalDbConfig]) -> None:
    for cfg in configs:
        url = cfg.connection_url
        if not url:
            continue
        try:
            engine = create_async_engine(
                url,
                pool_size=2,
                max_overflow=3,
                pool_recycle=3600,
                pool_pre_ping=True,
                connect_args={"server_settings": {
                    "statement_timeout": str(cfg.query_timeout_seconds * 1000),
                }},
            )
            _engines[cfg.name] = engine
            logger.info("Created async engine for external DB: %s", cfg.name)
        except Exception:
            logger.exception("Failed to create engine for external DB: %s", cfg.name)


def get_engine(db_name: str) -> AsyncEngine | None:
    return _engines.get(db_name)


async def close_engines() -> None:
    for name, engine in _engines.items():
        try:
            await engine.dispose()
            logger.info("Closed engine for external DB: %s", name)
        except Exception:
            logger.exception("Error closing engine for %s", name)
    _engines.clear()
