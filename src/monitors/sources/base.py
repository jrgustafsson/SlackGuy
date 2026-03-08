"""Base classes and utilities for monitor sources."""

import hashlib
import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Shared HTTP headers for all web fetching.
# Save-Data signals the server to return lighter content (fewer images, simpler layout).
# media=print in Accept tells content-negotiation-aware servers we prefer print-friendly HTML.
HTTP_HEADERS = {
    "User-Agent": USER_AGENT,
    "Save-Data": "on",
    "Sec-CH-Prefers-Reduced-Data": "?1",
    "Accept": "text/html;media=print, text/html;q=0.9, text/plain;q=0.8, */*;q=0.7",
}

# Cache parsed robots.txt per domain (refreshed daily)
_robots_cache: dict[str, tuple[RobotFileParser, float]] = {}
_ROBOTS_TTL = 86400  # 24 hours


@dataclass
class FetchedItem:
    external_id: str
    title: str
    url: str
    content: str
    published_at: datetime | None = None
    source_name: str = ""


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def check_robots_txt(url: str) -> bool:
    """Check if the URL is allowed by the domain's robots.txt. Returns True if allowed."""
    parsed = urlparse(url)
    domain = f"{parsed.scheme}://{parsed.netloc}"

    now = time.time()
    cached = _robots_cache.get(domain)
    if cached and (now - cached[1]) < _ROBOTS_TTL:
        return cached[0].can_fetch(USER_AGENT, url)

    rp = RobotFileParser()
    try:
        robots_url = f"{domain}/robots.txt"
        resp = httpx.get(robots_url, headers={"User-Agent": USER_AGENT}, timeout=10.0)
        if resp.status_code == 200:
            rp.parse(resp.text.splitlines())
        else:
            rp.allow_all = True
    except Exception:
        logger.debug("Could not fetch robots.txt for %s, allowing", domain)
        rp.allow_all = True

    _robots_cache[domain] = (rp, now)
    return rp.can_fetch(USER_AGENT, url)


class BaseSource(ABC):
    """Abstract base for monitor sources."""

    @abstractmethod
    async def fetch_items(self, url: str) -> list[FetchedItem]:
        """Fetch items from the source URL."""
        ...
