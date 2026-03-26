"""Scheduled task configuration — stored in BotConfig table with 'scheduled_task:' prefix."""

import json
import logging
import re
from dataclasses import dataclass, asdict
from datetime import datetime, timezone

from src.db.database import async_session
from src.db.models import BotConfig

logger = logging.getLogger(__name__)

CONFIG_KEY_PREFIX = "scheduled_task:"


@dataclass
class TaskConfig:
    name: str
    task_type: str  # "db", "web", "kb"
    instruction: str
    schedule_raw: str  # original string e.g. "every 6h"
    schedule_type: str  # "interval" or "cron"
    schedule_params: dict  # {"hours": 6} or {"hour": 9, "minute": 0}
    target_channel: str
    url: str | None = None  # for web tasks
    db_name: str | None = None  # for db tasks (None = auto-route)
    always_report: bool = False
    anomaly: bool = False
    is_paused: bool = False
    created_by: str = ""
    created_at: str = ""


def _slugify(text: str) -> str:
    """Generate a URL-safe slug from text."""
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:60] if slug else "task"


def generate_task_name(task_type: str, instruction: str) -> str:
    """Auto-generate a task name from type and instruction."""
    # Take first few meaningful words from the instruction
    words = re.sub(r"[^a-z0-9\s]", "", instruction.lower()).split()[:5]
    return _slugify(f"{task_type}-{'-'.join(words)}")


def _serialize(config: TaskConfig) -> str:
    return json.dumps(asdict(config))


def _deserialize(value: str) -> TaskConfig:
    data = json.loads(value)
    return TaskConfig(**data)


async def save_task(config: TaskConfig) -> None:
    key = f"{CONFIG_KEY_PREFIX}{config.name}"
    async with async_session() as session:
        existing = await session.get(BotConfig, key)
        if existing:
            existing.value = _serialize(config)
        else:
            session.add(BotConfig(key=key, value=_serialize(config)))
        await session.commit()
    logger.info("Task saved: %s", config.name)


async def delete_task(name: str) -> bool:
    key = f"{CONFIG_KEY_PREFIX}{name}"
    async with async_session() as session:
        existing = await session.get(BotConfig, key)
        if not existing:
            return False
        await session.delete(existing)
        await session.commit()
    logger.info("Task deleted: %s", name)
    return True


async def load_task(name: str) -> TaskConfig | None:
    key = f"{CONFIG_KEY_PREFIX}{name}"
    async with async_session() as session:
        row = await session.get(BotConfig, key)
        if not row or not row.value:
            return None
        return _deserialize(row.value)


async def load_all_tasks() -> list[TaskConfig]:
    from sqlalchemy import select

    async with async_session() as session:
        stmt = select(BotConfig).where(BotConfig.key.like(f"{CONFIG_KEY_PREFIX}%"))
        result = await session.execute(stmt)
        rows = result.scalars().all()
        configs = []
        for row in rows:
            try:
                configs.append(_deserialize(row.value))
            except Exception:
                logger.warning("Failed to deserialize task config: %s", row.key)
        return configs
