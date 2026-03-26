"""Monitor configuration — stored in BotConfig table with 'monitor_feed:' prefix."""

import re
from dataclasses import dataclass, field

from src.db.config_crud import BotConfigStore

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
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:60] if slug else "monitor"


def generate_monitor_name(monitor_type: str, url_or_query: str) -> str:
    if monitor_type == "search":
        return _slugify(f"search-{url_or_query}")
    from urllib.parse import urlparse
    parsed = urlparse(url_or_query)
    domain = parsed.netloc.replace("www.", "")
    path = parsed.path.rstrip("/").rsplit("/", 1)[-1] if parsed.path else ""
    if path:
        return _slugify(f"{domain}-{path}")
    return _slugify(domain or url_or_query)


_store = BotConfigStore(CONFIG_KEY_PREFIX, MonitorConfig)

# Delegate CRUD to shared store
save_monitor = _store.save
load_monitor = _store.load
delete_monitor = _store.delete
load_all_monitors = _store.load_all
