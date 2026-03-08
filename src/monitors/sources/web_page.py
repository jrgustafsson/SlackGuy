"""Web page change detection source."""

import hashlib
import logging
import re
from datetime import datetime, timezone

import httpx

from src.monitors.sources.base import BaseSource, FetchedItem, USER_AGENT

logger = logging.getLogger(__name__)

_MIN_CHANGE_LENGTH = 50


class WebPageSource(BaseSource):
    async def fetch_items(self, url: str) -> list[FetchedItem]:
        try:
            async with httpx.AsyncClient(
                headers={"User-Agent": USER_AGENT},
                follow_redirects=True,
                timeout=30.0,
            ) as client:
                resp = await client.get(url)
                resp.raise_for_status()
        except Exception:
            logger.warning("Failed to fetch web page: %s", url[:100])
            return []

        content_type = resp.headers.get("content-type", "")
        raw = resp.text

        # Strip HTML to get text content for hashing (avoids false positives from ad changes)
        if "html" in content_type.lower() or raw.strip().startswith("<"):
            from src.knowledge.url_learning import _strip_html
            text = _strip_html(raw)
        else:
            text = raw

        text = re.sub(r"\s+", " ", text).strip()

        if len(text) < _MIN_CHANGE_LENGTH:
            logger.info("Web page too short to monitor: %s (%d chars)", url[:80], len(text))
            return []

        external_id = hashlib.sha256(url.encode()).hexdigest()[:32]

        return [FetchedItem(
            external_id=external_id,
            title=url,
            url=url,
            content=text,
            published_at=datetime.now(timezone.utc),
            source_name=url,
        )]
