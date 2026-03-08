"""Auto-detect URL type (RSS/Atom vs HTML) and discover RSS feeds from web pages."""

import logging
import re
from urllib.parse import urljoin

import httpx

from src.monitors.sources.base import HTTP_HEADERS

logger = logging.getLogger(__name__)

# Content-Type values that indicate an RSS/Atom feed
_FEED_CONTENT_TYPES = (
    "application/rss+xml",
    "application/atom+xml",
    "application/xml",
    "text/xml",
)

# Regex to find <link> tags pointing to RSS/Atom feeds in HTML
_LINK_FEED_RE = re.compile(
    r"""<link\b[^>]*"""
    r"""type\s*=\s*["'](application/rss\+xml|application/atom\+xml)["']"""
    r"""[^>]*>""",
    re.IGNORECASE | re.DOTALL,
)

# Extract href from a <link> tag
_HREF_RE = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.IGNORECASE)

# Extract title from a <link> tag
_TITLE_RE = re.compile(r"""title\s*=\s*["']([^"']+)["']""", re.IGNORECASE)

# Quick check: does the body look like XML/RSS/Atom?
_XML_ROOT_RE = re.compile(
    r"^\s*(<\?xml\b|<rss\b|<feed\b|<rdf:RDF\b)", re.IGNORECASE
)


def _looks_like_feed(content_type: str, body: str) -> bool:
    """Check if the response looks like an RSS/Atom feed."""
    ct = content_type.lower().split(";")[0].strip()
    if ct in _FEED_CONTENT_TYPES:
        return True
    # Some servers return text/html for feeds — check the body
    # Strip BOM and whitespace before checking XML root element
    stripped = body[:500].lstrip("\ufeff").strip()
    if _XML_ROOT_RE.match(stripped):
        return True
    return False


def _extract_feed_links(html: str, base_url: str) -> list[dict]:
    """Parse HTML for <link type="application/rss+xml"> and similar tags.

    Returns list of {"url": ..., "title": ...} dicts.
    """
    feeds = []
    seen_urls: set[str] = set()

    for link_match in _LINK_FEED_RE.finditer(html[:50000]):
        tag = link_match.group(0)
        href_match = _HREF_RE.search(tag)
        if not href_match:
            continue
        href = href_match.group(1).strip()
        if not href:
            continue

        # Resolve relative URLs
        full_url = urljoin(base_url, href)
        if full_url in seen_urls:
            continue
        seen_urls.add(full_url)

        title = ""
        title_match = _TITLE_RE.search(tag)
        if title_match:
            title = title_match.group(1).strip()

        feeds.append({"url": full_url, "title": title})

    return feeds


async def detect_url_type(url: str) -> tuple[str, list[dict]]:
    """Fetch a URL and determine its type.

    Returns:
        (type, discovered_feeds) where:
        - type is "rss" if the URL itself is a feed, or "web_page" if it's HTML
        - discovered_feeds is a list of {"url": ..., "title": ...} dicts
          for any RSS/Atom feeds found in the page's <link> tags
          (empty if the URL is already a feed)
    """
    try:
        async with httpx.AsyncClient(
            headers=HTTP_HEADERS,
            follow_redirects=True,
            timeout=20.0,
        ) as client:
            resp = await client.get(url)
            resp.raise_for_status()
    except Exception:
        logger.warning("Could not fetch URL for type detection: %s", url[:100])
        # Fall back to web_page — the monitor check will handle the error later
        return "web_page", []

    content_type = resp.headers.get("content-type", "")
    body = resp.text
    logger.info(
        "URL type detection: status=%d, content_type=%s, body_start=%s, url=%s",
        resp.status_code, content_type[:60], repr(body[:40]), url[:100],
    )

    if _looks_like_feed(content_type, body):
        logger.info("URL auto-detected as RSS/Atom feed: %s", url[:100])
        return "rss", []

    # It's an HTML page — look for feed links
    discovered = _extract_feed_links(body, url)
    if discovered:
        logger.info(
            "Discovered %d RSS feed(s) on %s: %s",
            len(discovered), url[:80],
            [f["url"] for f in discovered],
        )

    return "web_page", discovered
