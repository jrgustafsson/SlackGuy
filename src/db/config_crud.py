"""Generic CRUD for dataclass configs stored in the BotConfig table."""

import json
import logging
from dataclasses import asdict

from src.db.database import async_session
from src.db.models import BotConfig

logger = logging.getLogger(__name__)


class BotConfigStore:
    """Generic save/load/delete/load_all for JSON-serialized dataclass configs.

    Usage:
        store = BotConfigStore("scheduled_task:", TaskConfig)
        await store.save(config)            # config.name is the key suffix
        config = await store.load("name")
        deleted = await store.delete("name")
        all_configs = await store.load_all()
    """

    def __init__(self, key_prefix: str, config_class: type, name_field: str = "name"):
        self.key_prefix = key_prefix
        self.config_class = config_class
        self.name_field = name_field

    def _key(self, name: str) -> str:
        return f"{self.key_prefix}{name}"

    def _serialize(self, config) -> str:
        return json.dumps(asdict(config))

    def _deserialize(self, value: str):
        data = json.loads(value)
        return self.config_class(**data)

    async def save(self, config) -> None:
        name = getattr(config, self.name_field)
        key = self._key(name)
        async with async_session() as session:
            existing = await session.get(BotConfig, key)
            if existing:
                existing.value = self._serialize(config)
            else:
                session.add(BotConfig(key=key, value=self._serialize(config)))
            await session.commit()
        logger.info("%s saved: %s", self.config_class.__name__, name)

    async def load(self, name: str):
        key = self._key(name)
        async with async_session() as session:
            row = await session.get(BotConfig, key)
            if not row or not row.value:
                return None
            return self._deserialize(row.value)

    async def delete(self, name: str) -> bool:
        key = self._key(name)
        async with async_session() as session:
            existing = await session.get(BotConfig, key)
            if not existing:
                return False
            await session.delete(existing)
            await session.commit()
        logger.info("%s deleted: %s", self.config_class.__name__, name)
        return True

    async def load_all(self) -> list:
        from sqlalchemy import select

        async with async_session() as session:
            stmt = select(BotConfig).where(BotConfig.key.like(f"{self.key_prefix}%"))
            result = await session.execute(stmt)
            rows = result.scalars().all()
            configs = []
            for row in rows:
                try:
                    configs.append(self._deserialize(row.value))
                except Exception:
                    logger.warning("Failed to deserialize config: %s", row.key)
            return configs
