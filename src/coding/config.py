"""Coding task configuration — stored in BotConfig table with 'coding_task:' prefix."""

import json
import re
from dataclasses import dataclass

from src.db.config_crud import BotConfigStore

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


class _CodingConfigStore(BotConfigStore):
    """Custom deserializer that strips the removed 'target_branch' field."""

    def _deserialize(self, value: str):
        data = json.loads(value)
        data.pop("target_branch", None)
        return self.config_class(**data)


_store = _CodingConfigStore(CONFIG_KEY_PREFIX, CodingTaskConfig)

# Delegate CRUD to shared store
save_coding_task = _store.save
load_coding_task = _store.load
delete_coding_task = _store.delete
load_all_coding_tasks = _store.load_all
