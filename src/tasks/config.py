"""Scheduled task configuration — stored in BotConfig table with 'scheduled_task:' prefix."""

import re
from dataclasses import dataclass

from src.db.config_crud import BotConfigStore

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


_store = BotConfigStore(CONFIG_KEY_PREFIX, TaskConfig)


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:60] if slug else "task"


def generate_task_name(task_type: str, instruction: str) -> str:
    words = re.sub(r"[^a-z0-9\s]", "", instruction.lower()).split()[:5]
    return _slugify(f"{task_type}-{'-'.join(words)}")


# Delegate CRUD to shared store
save_task = _store.save
load_task = _store.load
delete_task = _store.delete
load_all_tasks = _store.load_all
