import logging

from src.db.database import async_session
from src.db.models import BotConfig

logger = logging.getLogger(__name__)

CONFIG_KEY_PREFIX = "listen_channel:"


async def set_listening(channel_id: str, enabled: bool) -> None:
    key = f"{CONFIG_KEY_PREFIX}{channel_id}"
    async with async_session() as session:
        existing = await session.get(BotConfig, key)
        if existing:
            existing.value = "1" if enabled else "0"
        else:
            session.add(BotConfig(key=key, value="1" if enabled else "0"))
        await session.commit()
    logger.info("Channel %s listening set to %s", channel_id, enabled)


async def is_listening(channel_id: str) -> bool:
    key = f"{CONFIG_KEY_PREFIX}{channel_id}"
    async with async_session() as session:
        row = await session.get(BotConfig, key)
        return row is not None and row.value == "1"


async def get_all_listening_channels() -> list[str]:
    from sqlalchemy import select

    async with async_session() as session:
        stmt = select(BotConfig).where(
            BotConfig.key.like(f"{CONFIG_KEY_PREFIX}%"),
            BotConfig.value == "1",
        )
        result = await session.execute(stmt)
        rows = result.scalars().all()
        return [row.key.removeprefix(CONFIG_KEY_PREFIX) for row in rows]
