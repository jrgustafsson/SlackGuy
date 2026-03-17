"""Coding task configuration — stored in BotConfig table with 'coding_task:' prefix."""

import json
import logging
import re
from dataclasses import dataclass, asdict

from src.db.database import async_session
from src.db.models import BotConfig

logger = logging.getLogger(__name__)

CONFIG_KEY_PREFIX = "coding_task:"


@dataclass
class CodingTaskConfig:
    name: str
    project: str  # Azure DevOps project (resolved name)
    repo: str  # Repository name ("" = auto-detect from work item)
    tag: str  # Work item tag to filter on (e.g. "autocode")
    schedule_raw: str  # original string e.g. "every 6h"
    schedule_type: str  # "interval" or "cron"
    schedule_params: dict  # {"hours": 6} or {"hour": 9, "minute": 0}
    target_channel: str
    is_paused: bool = False
    created_by: str = ""
    created_at: str = ""


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:60] if slug else "code"


def generate_task_name(project: str, repo: str) -> str:
    if repo:
        return _slugify(f"code-{project}-{repo}")
    return _slugify(f"code-{project}")


def _serialize(config: CodingTaskConfig) -> str:
    return json.dumps(asdict(config))


def _deserialize(value: str) -> CodingTaskConfig:
    data = json.loads(value)
    data.pop("target_branch", None)  # removed field, auto-detected now
    return CodingTaskConfig(**data)


async def save_coding_task(config: CodingTaskConfig) -> None:
    key = f"{CONFIG_KEY_PREFIX}{config.name}"
    async with async_session() as session:
        existing = await session.get(BotConfig, key)
        if existing:
            existing.value = _serialize(config)
        else:
            session.add(BotConfig(key=key, value=_serialize(config)))
        await session.commit()
    logger.info("Coding task saved: %s", config.name)


async def delete_coding_task(name: str) -> bool:
    key = f"{CONFIG_KEY_PREFIX}{name}"
    async with async_session() as session:
        existing = await session.get(BotConfig, key)
        if not existing:
            return False
        await session.delete(existing)
        await session.commit()
    logger.info("Coding task deleted: %s", name)
    return True


async def load_coding_task(name: str) -> CodingTaskConfig | None:
    key = f"{CONFIG_KEY_PREFIX}{name}"
    async with async_session() as session:
        row = await session.get(BotConfig, key)
        if not row or not row.value:
            return None
        return _deserialize(row.value)


async def load_all_coding_tasks() -> list[CodingTaskConfig]:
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
                logger.warning("Failed to deserialize coding task config: %s", row.key)
        return configs
