"""RSS/Atom feed source."""

import hashlib
import logging
from datetime import datetime, timezone
from time import mktime

import feedparser

from src.monitors.sources.base import BaseSource, FetchedItem, USER_AGENT

logger = logging.getLogger(__name__)


class RssSource(BaseSource):
    async def fetch_items(self, url: str) -> list[FetchedItem]:
        feed = feedparser.parse(url, agent=USER_AGENT)
        if feed.bozo and not feed.entries:
            logger.warning("Feed parse error for %s: %s", url, feed.bozo_exception)
            return []

        items = []
        for entry in feed.entries:
            link = entry.get("link", "")
            guid = entry.get("id", link)
            external_id = hashlib.sha256(guid.encode()).hexdigest()[:32]

            title = entry.get("title", "Untitled")
            content = (
                entry.get("summary", "")
                or entry.get("description", "")
                or entry.get("content", [{}])[0].get("value", "") if entry.get("content") else ""
            )
            # Strip HTML from feed content
            if content and "<" in content:
                from src.knowledge.url_learning import _strip_html
                content = _strip_html(content)

            published = None
            if entry.get("published_parsed"):
                try:
                    published = datetime.fromtimestamp(
                        mktime(entry.published_parsed), tz=timezone.utc
                    )
                except (ValueError, OverflowError):
                    pass

            items.append(FetchedItem(
                external_id=external_id,
                title=title,
                url=link,
                content=content,
                published_at=published,
                source_name=feed.feed.get("title", url),
            ))

        logger.info("RSS fetched %d items from %s", len(items), url[:80])
        return items
