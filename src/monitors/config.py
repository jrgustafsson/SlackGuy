"""Monitor configuration — stored in BotConfig table with 'monitor_feed:' prefix."""

import json
import logging
import re
from dataclasses import dataclass, field, asdict

from src.db.database import async_session
from src.db.models import BotConfig

logger = logging.getLogger(__name__)

CONFIG_KEY_PREFIX = "monitor_feed:"


@dataclass
class MonitorConfig:
    name: str
    type: str  # "rss" | "web_page" | "search"
    url: str
    keywords: list[str] = field(default_factory=list)
    check_interval_hours: int = 24
    target_channel: str = ""
    is_paused: bool = False
    created_by: str = ""
    display_name: str = ""
    post_threshold: float | None = None    # per-monitor override (None = use global)
    ingest_threshold: float | None = None  # per-monitor override (None = use global 0.3)


def _slugify(text: str) -> str:
    """Generate a URL-safe slug from text."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:60] if slug else "monitor"


def generate_monitor_name(monitor_type: str, url_or_query: str) -> str:
    """Auto-generate a monitor name from type and URL/query."""
    if monitor_type == "search":
        return _slugify(f"search-{url_or_query}")
    from urllib.parse import urlparse
    parsed = urlparse(url_or_query)
    domain = parsed.netloc.replace("www.", "")
    path = parsed.path.rstrip("/").rsplit("/", 1)[-1] if parsed.path else ""
    if path:
        return _slugify(f"{domain}-{path}")
    return _slugify(domain or url_or_query)


def _serialize(config: MonitorConfig) -> str:
    return json.dumps(asdict(config))


def _deserialize(key: str, value: str) -> MonitorConfig:
    data = json.loads(value)
    return MonitorConfig(**data)


async def save_monitor(config: MonitorConfig) -> None:
    key = f"{CONFIG_KEY_PREFIX}{config.name}"
    async with async_session() as session:
        existing = await session.get(BotConfig, key)
        if existing:
            existing.value = _serialize(config)
        else:
            session.add(BotConfig(key=key, value=_serialize(config)))
        await session.commit()
    logger.info("Monitor saved: %s", config.name)


async def delete_monitor(name: str) -> bool:
    key = f"{CONFIG_KEY_PREFIX}{name}"
    async with async_session() as session:
        existing = await session.get(BotConfig, key)
        if not existing:
            return False
        await session.delete(existing)
        await session.commit()
    logger.info("Monitor deleted: %s", name)
    return True


async def load_monitor(name: str) -> MonitorConfig | None:
    key = f"{CONFIG_KEY_PREFIX}{name}"
    async with async_session() as session:
        row = await session.get(BotConfig, key)
        if not row or not row.value:
            return None
        return _deserialize(key, row.value)


async def load_all_monitors() -> list[MonitorConfig]:
    from sqlalchemy import select

    async with async_session() as session:
        stmt = select(BotConfig).where(BotConfig.key.like(f"{CONFIG_KEY_PREFIX}%"))
        result = await session.execute(stmt)
        rows = result.scalars().all()
        configs = []
        for row in rows:
            try:
                configs.append(_deserialize(row.key, row.value))
            except Exception:
                logger.warning("Failed to deserialize monitor config: %s", row.key)
        return configs
