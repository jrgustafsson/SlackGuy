"""Smart Thread Watcher — detect valuable threads and suggest saving them."""

import json
import logging
from datetime import datetime, timedelta, timezone

from src.config import settings
from src.db.database import async_session
from src.db.models import BotConfig
from src.llm.client import achat
from src.llm.prompts import THREAD_EVALUATE_SYSTEM, THREAD_EVALUATE_PROMPT

logger = logging.getLogger(__name__)

_WATCHED_PREFIX = "thread_watched:"
_MIN_REPLIES = 5
_MAX_THREAD_AGE_HOURS = 48
_MAX_CHANNELS_PER_RUN = 20
_MAX_THREADS_PER_CHANNEL = 5

# Marker text in suggestion messages — used to identify them on reaction
SUGGESTION_MARKER = "[thread-watcher]"


async def evaluate_thread(messages: list[str]) -> dict:
    """LLM scores thread for knowledge value.

    Returns dict with keys: worth_saving (bool), topic (str).
    """
    combined = "\n".join(messages[:30])  # Cap at 30 messages
    prompt = THREAD_EVALUATE_PROMPT.format(messages=combined[:4000])

    try:
        raw = await achat(
            prompt=prompt,
            system=THREAD_EVALUATE_SYSTEM,
            model=settings.scoring_model,
            max_tokens=200,
            temperature=0.1,
            operation="thread_evaluate",
        )
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        start = raw.find("{")
        if start >= 0:
            data = json.loads(raw[start:])
            return {
                "worth_saving": data.get("worth_saving", False),
                "topic": data.get("topic", ""),
            }
    except Exception:
        logger.warning("Thread evaluation failed", exc_info=True)

    return {"worth_saving": False, "topic": ""}


async def _is_already_watched(channel_id: str, thread_ts: str) -> bool:
    """Check if we've already evaluated this thread."""
    key = f"{_WATCHED_PREFIX}{channel_id}:{thread_ts}"
    async with async_session() as session:
        row = await session.get(BotConfig, key)
        return row is not None


async def _mark_watched(channel_id: str, thread_ts: str) -> None:
    """Mark a thread as evaluated so we don't re-check it."""
    key = f"{_WATCHED_PREFIX}{channel_id}:{thread_ts}"
    async with async_session() as session:
        existing = await session.get(BotConfig, key)
        if not existing:
            session.add(BotConfig(key=key, value=datetime.now(timezone.utc).isoformat()))
            await session.commit()


async def get_threads_to_evaluate(channel_id: str, client, bot_user_id: str) -> list[dict]:
    """Find recent threads with 5+ replies that haven't been evaluated yet."""
    try:
        result = client.conversations_history(channel=channel_id, limit=50)
        messages = result.get("messages", [])
    except Exception:
        logger.debug("Could not fetch history for channel %s", channel_id)
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(hours=_MAX_THREAD_AGE_HOURS)
    candidates = []

    for msg in messages:
        reply_count = msg.get("reply_count", 0)
        if reply_count < _MIN_REPLIES:
            continue

        ts = msg.get("ts", "")
        # Skip old threads
        try:
            msg_time = datetime.fromtimestamp(float(ts), tz=timezone.utc)
            if msg_time < cutoff:
                continue
        except (ValueError, OSError):
            continue

        # Skip threads where bot already posted
        reply_users = msg.get("reply_users", [])
        if bot_user_id in reply_users:
            continue

        # Skip already watched
        if await _is_already_watched(channel_id, ts):
            continue

        candidates.append({"channel_id": channel_id, "thread_ts": ts, "reply_count": reply_count})

        if len(candidates) >= _MAX_THREADS_PER_CHANNEL:
            break

    return candidates


async def run_thread_watcher(slack_client) -> int:
    """Scan all bot channels for valuable threads. Returns count of suggestions posted."""
    if not slack_client:
        return 0

    # Get bot's own user ID
    try:
        auth = slack_client.auth_test()
        bot_user_id = auth.get("user_id", "")
    except Exception:
        logger.warning("Thread watcher: could not get bot user ID")
        return 0

    # Get channels the bot is a member of
    try:
        result = slack_client.users_conversations(
            types="public_channel,private_channel", limit=200, exclude_archived=True,
        )
        channels = result.get("channels", [])
    except Exception:
        logger.warning("Thread watcher: could not list bot channels")
        return 0

    logger.info("Thread watcher: scanning %d channels", min(len(channels), _MAX_CHANNELS_PER_RUN))
    suggestions = 0

    for ch in channels[:_MAX_CHANNELS_PER_RUN]:
        channel_id = ch.get("id", "")
        if not channel_id:
            continue

        candidates = await get_threads_to_evaluate(channel_id, slack_client, bot_user_id)
        if not candidates:
            continue

        for thread in candidates:
            try:
                # Fetch thread messages
                replies = slack_client.conversations_replies(
                    channel=channel_id, ts=thread["thread_ts"], limit=30,
                )
                messages = replies.get("messages", [])

                # Extract human messages
                human_msgs = []
                for m in messages:
                    if m.get("bot_id") or m.get("subtype"):
                        continue
                    text = m.get("text", "").strip()
                    if text:
                        human_msgs.append(text)

                if len(human_msgs) < _MIN_REPLIES:
                    await _mark_watched(channel_id, thread["thread_ts"])
                    continue

                # Evaluate with LLM
                result = await evaluate_thread(human_msgs)

                if result["worth_saving"] and result["topic"]:
                    # Post suggestion in thread
                    topic = result["topic"]
                    slack_client.chat_postMessage(
                        channel=channel_id,
                        thread_ts=thread["thread_ts"],
                        text=(
                            f":bulb: This thread looks like it contains useful knowledge"
                            f" about *{topic}*.\n"
                            f"React with :white_check_mark: to save it to the knowledge base.\n"
                            f"_{SUGGESTION_MARKER}_"
                        ),
                    )
                    suggestions += 1
                    logger.info(
                        "Thread watcher: suggested saving thread %s in %s (topic: %s)",
                        thread["thread_ts"], channel_id, topic,
                    )

                await _mark_watched(channel_id, thread["thread_ts"])

            except Exception:
                logger.debug(
                    "Thread watcher: error processing thread %s in %s",
                    thread["thread_ts"], channel_id, exc_info=True,
                )

    logger.info("Thread watcher: scan complete — %d suggestions posted", suggestions)
    return suggestions


async def cleanup_old_markers(days: int = 7) -> int:
    """Remove old thread_watched markers to prevent BotConfig bloat."""
    from sqlalchemy import select, delete

    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    async with async_session() as session:
        stmt = (
            select(BotConfig)
            .where(BotConfig.key.like(f"{_WATCHED_PREFIX}%"))
        )
        result = await session.execute(stmt)
        rows = result.scalars().all()

        removed = 0
        for row in rows:
            if row.value and row.value < cutoff:
                await session.delete(row)
                removed += 1

        if removed:
            await session.commit()

    if removed:
        logger.info("Thread watcher: cleaned up %d old markers", removed)
    return removed
