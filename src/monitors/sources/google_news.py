"""Google News RSS search wrapper."""

import logging
from urllib.parse import quote_plus

from src.monitors.sources.base import FetchedItem
from src.monitors.sources.rss import RssSource

logger = logging.getLogger(__name__)

GOOGLE_NEWS_RSS = "https://news.google.com/rss/search?q={query}&hl=en"


class GoogleNewsSource(RssSource):
    async def fetch_items(self, query: str) -> list[FetchedItem]:
        url = GOOGLE_NEWS_RSS.format(query=quote_plus(query))
        logger.info("Google News search: %s", query)
        items = await super().fetch_items(url)
        for item in items:
            item.source_name = f"Google News: {query}"
        return items
