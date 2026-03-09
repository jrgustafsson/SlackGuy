"""Monitor processing pipeline: fetch -> dedupe -> score -> ingest -> post."""

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select

from src.config import settings
from src.db.database import async_session
from src.db.models import Learning, MonitorItem
from src.knowledge.ingestion import ingest_learning
from src.llm.client import achat
from src.llm.prompts import MONITOR_RELEVANCE_PROMPT, MONITOR_RELEVANCE_SYSTEM
from src.monitors.config import MonitorConfig
from src.monitors.sources.base import (
    BaseSource,
    FetchedItem,
    check_robots_txt,
    content_hash,
)
from src.monitors.sources.google_news import GoogleNewsSource
from src.monitors.sources.rss import RssSource
from src.monitors.sources.web_page import WebPageSource

logger = logging.getLogger(__name__)

_MAX_CONTENT_FOR_LLM = 2000
_INTER_ITEM_DELAY = 2.0  # seconds between LLM calls
_MAX_POST_AGE_DAYS = 60  # don't post items older than this to the news channel
_DEFAULT_POST_THRESHOLD = 0.7
_cached_monitor_context: str | None = None
_cached_post_threshold: float | None = None

_SOURCE_MAP: dict[str, BaseSource] = {
    "rss": RssSource(),
    "search": GoogleNewsSource(),
    "web_page": WebPageSource(),
}

# Category emoji mapping
_CATEGORY_EMOJI = {
    "hiring": ":briefcase:",
    "product_launch": ":rocket:",
    "partnership": ":handshake:",
    "acquisition": ":bank:",
    "funding": ":moneybag:",
    "competitor_move": ":eyes:",
    "industry_news": ":newspaper:",
    "regulatory": ":scales:",
    "other": ":bulb:",
}


@dataclass
class CheckResult:
    """Result of a single item check — used for Slack feedback."""
    title: str
    score: float
    category: str
    interesting: bool
    action: str  # "post+ingest", "ingest-only", "skip"
    summary: str


@dataclass
class MonitorCheckResult:
    """Aggregate result of a monitor check cycle."""
    fetched: int = 0
    new: int = 0
    processed: int = 0
    items: list[CheckResult] = field(default_factory=list)


async def _get_post_threshold() -> float:
    """Load the posting threshold: BotConfig > default 0.7."""
    global _cached_post_threshold
    if _cached_post_threshold is not None:
        return _cached_post_threshold

    from src.db.models import BotConfig

    try:
        async with async_session() as session:
            row = await session.get(BotConfig, "monitor_post_threshold")
            if row and row.value:
                _cached_post_threshold = float(row.value)
                return _cached_post_threshold
    except Exception:
        logger.debug("Could not load monitor_post_threshold from DB")

    _cached_post_threshold = _DEFAULT_POST_THRESHOLD
    return _cached_post_threshold


async def run_monitor_check(
    config: MonitorConfig, slack_client=None,
) -> MonitorCheckResult:
    """Run a full check cycle for a monitor."""
    global _cached_monitor_context, _cached_post_threshold
    _cached_monitor_context = None  # Refresh context each check cycle
    _cached_post_threshold = None  # Refresh threshold each check cycle

    result = MonitorCheckResult()

    source = _SOURCE_MAP.get(config.type)
    if not source:
        logger.warning("Unknown monitor type: %s", config.type)
        return result

    # Check robots.txt for non-search sources
    if config.type != "search" and not check_robots_txt(config.url):
        logger.info("Monitor %s: blocked by robots.txt for %s", config.name, config.url)
        return result

    try:
        items = await source.fetch_items(config.url)
    except Exception:
        logger.warning("Monitor %s: fetch failed", config.name, exc_info=True)
        return result

    result.fetched = len(items)
    if not items:
        logger.info("Monitor %s: no items fetched", config.name)
        return result

    new_items = await _filter_seen(config.name, items)
    result.new = len(new_items)
    if not new_items:
        logger.info("Monitor %s: all %d items already seen", config.name, len(items))
        return result

    global_post_threshold = await _get_post_threshold()
    post_threshold = config.post_threshold if config.post_threshold is not None else global_post_threshold
    ingest_threshold = config.ingest_threshold if config.ingest_threshold is not None else 0.3
    if len(new_items) > 10:
        logger.warning(
            "Monitor %s: %d new items to score — high LLM cost expected",
            config.name, len(new_items),
        )
    logger.info(
        "Monitor %s: %d new items to process (post=%.2f, ingest=%.2f%s)",
        config.name, len(new_items), post_threshold, ingest_threshold,
        " [custom]" if config.post_threshold is not None or config.ingest_threshold is not None else "",
    )

    for item in new_items:
        try:
            score_result, score_tokens = await _score_relevance(item, config.keywords)
            relevance = score_result.get("relevance_score", 0.0)
            category = score_result.get("category", "other")
            summary = score_result.get("summary", "")
            is_interesting = score_result.get("is_interesting", False)

            learning_id = None
            was_posted = False

            # Check if item is too old to post
            too_old = False
            if item.published_at:
                age = datetime.now(timezone.utc) - item.published_at
                too_old = age.days > _MAX_POST_AGE_DAYS

            # Determine action
            action = "skip"
            if relevance >= post_threshold and is_interesting:
                action = "ingest-only (old)" if too_old else "post+ingest"
            elif relevance >= ingest_threshold:
                action = "ingest-only"
            graphiti_est = 0
            if action.startswith(("post+ingest", "ingest")):
                # Rough estimate: ~2000 tokens per Graphiti chunk
                chunk_count = max(1, len(item.content or "") // 1500 + 1)
                graphiti_est = chunk_count * 2000
            logger.info(
                "Monitor %s | %s | score=%.2f interesting=%s category=%s -> %s | "
                "tokens: score=%d, graphiti_est~%d, total~%d",
                config.name, item.title[:50], relevance, is_interesting, category, action,
                score_tokens, graphiti_est, score_tokens + graphiti_est,
            )

            result.items.append(CheckResult(
                title=item.title[:80],
                score=relevance,
                category=category,
                interesting=is_interesting,
                action=action,
                summary=summary[:120] if summary else "",
            ))

            # Score >= ingest threshold: ingest as learning (skip if URL already in KB)
            if relevance >= ingest_threshold:
                existing_id = await _find_existing_learning(item.url)
                if existing_id:
                    logger.info(
                        "Monitor %s: URL already in KB, skipping ingestion: %s",
                        config.name, item.url[:80],
                    )
                    learning_id = existing_id
                else:
                    text_parts = [f"[Source: {item.source_name}]", f"Title: {item.title}"]
                    if summary:
                        text_parts.append(f"\n{summary}")
                    if item.content:
                        text_parts.append(f"\n{item.content[:1000]}")
                    learning_text = "\n".join(text_parts)

                    learning = await ingest_learning(
                        text=learning_text,
                        author_id=f"monitor:{config.name}",
                        author_name=item.source_name or config.display_name or config.name,
                        source_url=item.url[:2000] if item.url else None,
                        source_type="web_monitor",
                    )
                    learning_id = learning.id

            # Score >= post threshold and interesting: post to news channel (skip old)
            if relevance >= post_threshold and is_interesting and slack_client and not too_old:
                was_posted = await _post_to_channel(
                    slack_client, config, item, summary, category,
                    learning_id=learning_id, score=relevance,
                )

            await _record_item(
                monitor_name=config.name,
                item=item,
                relevance_score=relevance,
                was_posted=was_posted,
                learning_id=learning_id,
            )
            result.processed += 1

            if result.processed < len(new_items):
                await asyncio.sleep(_INTER_ITEM_DELAY)

        except Exception:
            logger.warning(
                "Monitor %s: failed to process item %s",
                config.name, item.external_id, exc_info=True,
            )

    logger.info(
        "Monitor %s: processed %d/%d new items", config.name, result.processed, len(new_items),
    )
    return result


async def _filter_seen(
    monitor_name: str, items: list[FetchedItem]
) -> list[FetchedItem]:
    """Filter out items already seen or ingested (within this monitor or across monitors)."""
    external_ids = [item.external_id for item in items]
    async with async_session() as session:
        # Same-monitor dedup: check external_id, content_hash, and learning_id
        stmt = select(
            MonitorItem.external_id, MonitorItem.content_hash, MonitorItem.learning_id,
        ).where(
            MonitorItem.monitor_name == monitor_name,
            MonitorItem.external_id.in_(external_ids),
        )
        result = await session.execute(stmt)
        seen = {
            row.external_id: (row.content_hash, row.learning_id)
            for row in result
        }

        # Cross-monitor dedup: skip items whose URL was already ingested by any monitor
        item_urls = [item.url for item in items if item.url]
        cross_seen_urls: set[str] = set()
        if item_urls:
            stmt2 = select(MonitorItem.url).where(
                MonitorItem.monitor_name != monitor_name,
                MonitorItem.url.in_(item_urls),
                MonitorItem.learning_id.isnot(None),
            )
            result2 = await session.execute(stmt2)
            cross_seen_urls = {row.url for row in result2}

    new_items = []
    skipped_cross = 0
    for item in items:
        # Skip if already ingested by another monitor
        if item.url and item.url in cross_seen_urls:
            skipped_cross += 1
            continue

        c_hash = content_hash(item.content)
        if item.external_id not in seen:
            new_items.append(item)
        else:
            old_hash, old_learning_id = seen[item.external_id]
            # Only re-process if content changed AND wasn't already ingested
            if old_hash != c_hash and old_learning_id is None:
                new_items.append(item)

    if skipped_cross:
        logger.info(
            "Monitor %s: %d items skipped (already ingested by other monitors)",
            monitor_name, skipped_cross,
        )
    return new_items


async def _find_existing_learning(url: str):
    """Find an existing learning with this source_url (avoids duplicate ingestion)."""
    if not url:
        return None
    async with async_session() as session:
        stmt = select(Learning.id).where(
            Learning.source_url == url,
            Learning.is_deleted == False,
        ).limit(1)
        result = await session.execute(stmt)
        return result.scalar_one_or_none()


def _extract_json(raw: str) -> dict | None:
    """Try to extract a JSON object from raw LLM output, repairing if needed."""
    raw = raw.strip()
    # Strip markdown fences
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()

    # Try direct parse first
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass

    # Find the first { and try to extract JSON from there
    start = raw.find("{")
    if start < 0:
        return None
    fragment = raw[start:]

    # Try direct parse of the fragment
    try:
        return json.loads(fragment)
    except json.JSONDecodeError:
        pass

    # Repair truncated JSON: close any open strings and braces
    repaired = fragment.rstrip()
    # Close an open string value
    if repaired.count('"') % 2 == 1:
        repaired += '"'
    # Close the object
    if not repaired.endswith("}"):
        repaired += "}"
    try:
        return json.loads(repaired)
    except json.JSONDecodeError:
        return None


async def _get_monitor_context() -> str:
    """Load team context for relevance scoring: BotConfig > env var > empty."""
    global _cached_monitor_context
    if _cached_monitor_context is not None:
        return _cached_monitor_context

    from src.db.models import BotConfig

    try:
        async with async_session() as session:
            row = await session.get(BotConfig, "monitor_context")
            if row and row.value:
                _cached_monitor_context = row.value
                return _cached_monitor_context
    except Exception:
        logger.debug("Could not load monitor_context from DB")

    _cached_monitor_context = settings.monitor_context
    return _cached_monitor_context


def _build_relevance_system(team_context: str) -> str:
    """Build the relevance system prompt with optional team context."""
    ctx = ""
    if team_context:
        ctx = f"\nTeam context:\n{team_context}\n"
    return MONITOR_RELEVANCE_SYSTEM.format(team_context=ctx)


async def _score_relevance(item: FetchedItem, keywords: list[str]) -> tuple[dict, int]:
    """Use LLM to evaluate relevance of an item. Returns (result_dict, score_tokens)."""
    truncated_content = item.content[:_MAX_CONTENT_FOR_LLM]
    prompt = MONITOR_RELEVANCE_PROMPT.format(
        keywords=", ".join(keywords) if keywords else "(none specified)",
        title=item.title,
        source=item.source_name,
        content=truncated_content,
    )

    team_context = await _get_monitor_context()
    system_prompt = _build_relevance_system(team_context)

    fallback = {
        "relevance_score": 0.2,
        "category": "other",
        "summary": item.title,
        "is_interesting": False,
    }

    try:
        raw = await achat(
            prompt=prompt,
            system=system_prompt,
            model=settings.scoring_model,
            max_tokens=1024,
            temperature=0.1,
            operation="monitor_score",
        )
        score_tokens = getattr(raw, "input_tokens", 0) + getattr(raw, "output_tokens", 0)
        result = _extract_json(raw)
        if result and "relevance_score" in result:
            logger.info(
                "Relevance score for '%s': %s",
                item.title[:60], json.dumps(result, ensure_ascii=False),
            )
            return result, score_tokens

        logger.warning(
            "Failed to parse relevance JSON for '%s'. Raw LLM output: %s",
            item.title[:60], raw[:500],
        )
        return fallback, score_tokens
    except Exception:
        logger.warning("LLM call failed for '%s'", item.title[:60], exc_info=True)
        return fallback, 0


async def _get_news_channel() -> str:
    """Resolve the news channel: BotConfig (set via Slack command) > env var."""
    from src.db.models import BotConfig

    async with async_session() as session:
        row = await session.get(BotConfig, "monitor_news_channel")
        if row and row.value:
            return row.value
    return settings.monitor_news_channel


async def _post_to_channel(
    slack_client, config: MonitorConfig, item: FetchedItem,
    summary: str, category: str, learning_id=None, score: float | None = None,
) -> bool:
    """Post an interesting item to the news channel."""
    from src.slack.formatters import monitor_news_blocks

    channel = config.target_channel or await _get_news_channel()
    if not channel:
        logger.warning("No news channel configured — skipping post for %s", item.title[:60])
        return False

    published = ""
    if item.published_at:
        published = item.published_at.strftime("%Y-%m-%d")

    blocks = monitor_news_blocks(
        title=item.title,
        url=item.url,
        summary=summary,
        source_name=item.source_name,
        category=category,
        published=published,
        monitor_name=config.display_name or config.name,
        learning_id=str(learning_id) if learning_id else None,
        score=score,
    )

    try:
        slack_client.chat_postMessage(
            channel=channel,
            blocks=blocks,
            text=f"{item.title} — {summary}",
        )
        logger.info("Posted to news channel %s: %s", channel, item.title[:60])
        return True
    except Exception:
        logger.warning("Failed to post to news channel %s", channel, exc_info=True)
        return False


async def _record_item(
    monitor_name: str,
    item: FetchedItem,
    relevance_score: float,
    was_posted: bool,
    learning_id=None,
) -> None:
    """Record a processed item in monitor_items table."""
    c_hash = content_hash(item.content)
    async with async_session() as session:
        # Check for existing (update if content changed)
        stmt = select(MonitorItem).where(
            MonitorItem.monitor_name == monitor_name,
            MonitorItem.external_id == item.external_id,
        )
        result = await session.execute(stmt)
        existing = result.scalar_one_or_none()

        if existing:
            existing.content_hash = c_hash
            existing.relevance_score = relevance_score
            existing.was_posted = was_posted
            if learning_id:
                existing.learning_id = learning_id
        else:
            import uuid
            session.add(MonitorItem(
                id=uuid.uuid4(),
                monitor_name=monitor_name,
                external_id=item.external_id,
                content_hash=c_hash,
                title=item.title[:500],
                url=item.url[:1000],
                relevance_score=relevance_score,
                was_posted=was_posted,
                learning_id=learning_id,
                first_seen=datetime.now(timezone.utc),
            ))
        await session.commit()
