"""Slack command handler for web monitors."""

import logging
import re

from src.async_loop import run_async
from src.config import settings
from src.monitors.config import (
    MonitorConfig,
    delete_monitor,
    generate_monitor_name,
    load_all_monitors,
    load_monitor,
    save_monitor,
)

logger = logging.getLogger(__name__)

# Accept "monitor", "monitors", "monitoring" as prefix
_M = r"monit(?:or|ors|oring)"

# Parse: monitor add search <keywords> [every Nh]
_ADD_SEARCH_RE = re.compile(
    rf"^{_M}\s+add\s+search\s+(.+)$",
    re.IGNORECASE,
)
# Parse: monitor add <url> [keywords] [every Nh]
# Also accepts legacy explicit type: monitor add rss/page <url> ...
# Handles Slack URL formats: plain URL, <URL>, and <URL|display_text>.
_ADD_URL_RE = re.compile(
    rf"^{_M}\s+add\s+(?:(?:rss|page)\s+)?<?([^\s|>]+)(?:\|[^>]*)?>?"
    r"(?:\s+(.+))?$",
    re.IGNORECASE,
)
# Parse: monitor <action> <name>
_ACTION_RE = re.compile(
    rf"^{_M}\s+(remove|delete|pause|resume|check)\s+(\S+)\s*$",
    re.IGNORECASE,
)
# Parse: monitor channel #channel or monitor channel <#C123|channel>
_CHANNEL_RE = re.compile(
    rf"^{_M}\s+channel\s+(?:<#(\w+)\|[^>]*>|#?(\S+))\s*$",
    re.IGNORECASE,
)
# Parse: monitor interval <name> <hours>
_INTERVAL_RE = re.compile(
    rf"^{_M}\s+interval\s+(\S+)\s+(\d+)\s*$",
    re.IGNORECASE,
)
# Parse: monitor context [text...]
_CONTEXT_RE = re.compile(
    rf"^{_M}\s+context(?:\s+(.+))?$",
    re.IGNORECASE | re.DOTALL,
)
# Parse: monitor threshold [value] OR monitor threshold <name> [value|clear]
_THRESHOLD_RE = re.compile(
    rf"^{_M}\s+threshold(?:\s+(.+))?\s*$",
    re.IGNORECASE,
)
# Parse optional "every Nh" from the tail of add commands
_EVERY_RE = re.compile(r"\s+every\s+(\d+)\s*h\s*$", re.IGNORECASE)


def handle_monitor(text: str, user_id: str, channel_id: str, say, thread_ts=None):
    """Dispatch monitor subcommands."""
    cleaned = text.strip()

    if re.match(rf"^{_M}\s*$", cleaned, re.IGNORECASE) or re.match(
        rf"^{_M}\s+(list|status)\s*$", cleaned, re.IGNORECASE
    ):
        _handle_list(say, thread_ts)
        return

    # Search monitors (must be checked before URL add)
    search_match = _ADD_SEARCH_RE.match(cleaned)
    if search_match:
        _handle_add_search(search_match.group(1).strip(), user_id, say, thread_ts)
        return

    # URL-based monitors (auto-detect type)
    url_match = _ADD_URL_RE.match(cleaned)
    if url_match:
        url = url_match.group(1)
        rest = (url_match.group(2) or "").strip()
        _handle_add_url(url, rest, user_id, say, thread_ts)
        return

    action_match = _ACTION_RE.match(cleaned)
    if action_match:
        action = action_match.group(1).lower()
        name = action_match.group(2)
        if action in ("remove", "delete"):
            _handle_remove(name, say, thread_ts)
        elif action == "pause":
            _handle_pause(name, say, thread_ts)
        elif action == "resume":
            _handle_resume(name, say, thread_ts)
        elif action == "check":
            _handle_check(name, say, thread_ts)
        return

    # "monitor check" (no name) — check all
    if re.match(rf"^{_M}\s+check\s*$", cleaned, re.IGNORECASE):
        _handle_check_all(say, thread_ts)
        return

    channel_match = _CHANNEL_RE.match(cleaned)
    if channel_match:
        channel = channel_match.group(1) or channel_match.group(2)
        _handle_set_channel(channel, say, thread_ts)
        return

    context_match = _CONTEXT_RE.match(cleaned)
    if context_match:
        context_text = (context_match.group(1) or "").strip()
        _handle_context(context_text, say, thread_ts)
        return

    interval_match = _INTERVAL_RE.match(cleaned)
    if interval_match:
        name = interval_match.group(1)
        hours = int(interval_match.group(2))
        _handle_interval(name, hours, say, thread_ts)
        return

    threshold_match = _THRESHOLD_RE.match(cleaned)
    if threshold_match:
        value_str = (threshold_match.group(1) or "").strip()
        _handle_threshold(value_str, say, thread_ts)
        return

    say(
        text=(
            "Usage:\n"
            "• `monitor add <url> [keywords] [every Nh]` — auto-detects RSS feeds\n"
            "• `monitor add search <keywords> [every Nh]`\n"
            "• `monitor list`\n"
            "• `monitor check [name]`\n"
            "• `monitor pause/resume <name>`\n"
            "• `monitor remove <name>`\n"
            "• `monitor channel #channel`\n"
            "• `monitor interval <name> <hours>`\n"
            "• `monitor threshold [value]` — set global posting threshold\n"
            "• `monitor threshold <name> [value|clear]` — per-monitor threshold\n"
            "• `monitor context <description>` — set team/industry context for scoring"
        ),
        thread_ts=thread_ts,
    )


def _parse_keywords_and_interval(rest: str) -> tuple[list[str], int]:
    """Extract keywords and optional 'every Nh' interval from trailing text."""
    interval = settings.monitor_default_interval_hours
    every_match = _EVERY_RE.search(rest)
    if every_match:
        interval = int(every_match.group(1))
        rest = _EVERY_RE.sub("", rest).strip()
    keywords = rest.split() if rest else []
    return keywords, interval


def _save_and_schedule(config: MonitorConfig) -> None:
    """Persist a monitor config and add it to the running scheduler."""
    run_async(save_monitor(config))
    try:
        from src.monitors.scheduler import add_monitor_to_scheduler
        from src.scheduler.jobs import get_scheduler
        scheduler = get_scheduler()
        if scheduler:
            add_monitor_to_scheduler(scheduler, config)
    except Exception:
        logger.debug("Could not add monitor to scheduler (may not be running)")


def _handle_add_url(url: str, rest: str, user_id: str, say, thread_ts):
    """Add a URL monitor with auto-detection of RSS vs web page."""
    # Slack sometimes encodes & as &amp; in URLs
    url = url.replace("&amp;", "&")
    keywords, interval = _parse_keywords_and_interval(rest)

    say(text=f":mag: Checking {url} ...", thread_ts=thread_ts)

    from src.monitors.discovery import detect_url_type
    url_type, discovered_feeds = run_async(detect_url_type(url))

    # If the URL is a web page and we found RSS feeds, prefer the RSS feeds
    # and skip the web_page monitor to avoid duplicate articles.
    if url_type == "web_page" and discovered_feeds:
        added_feeds: list[str] = []
        for feed in discovered_feeds:
            feed_url = feed["url"]
            feed_title = feed.get("title", "")
            feed_name = generate_monitor_name("rss", feed_url)

            if run_async(load_monitor(feed_name)):
                added_feeds.append(f"`{feed_name}` (already exists)")
                continue

            feed_config = MonitorConfig(
                name=feed_name,
                type="rss",
                url=feed_url,
                keywords=keywords,
                check_interval_hours=interval,
                created_by=user_id,
                display_name=feed_title or feed_name,
            )
            _save_and_schedule(feed_config)
            added_feeds.append(f"`{feed_name}` ({feed_url})")

        lines = [
            f":satellite_antenna: Found {len(discovered_feeds)} RSS feed(s) on {url}:",
        ]
        for f in added_feeds:
            lines.append(f"  • {f}")
        if keywords:
            lines.append(f"Keywords: {', '.join(keywords)}")
        lines.append(f"Interval: every {interval}h")
        lines.append("_RSS feeds preferred over web page monitoring to avoid duplicates._")
        lines.append("First check will run shortly.")
        say(text="\n".join(lines), thread_ts=thread_ts)
        return

    # No RSS feeds found (or URL is already an RSS feed) — add as-is
    name = generate_monitor_name(url_type, url)
    existing = run_async(load_monitor(name))
    if existing:
        say(
            text=f"A monitor named `{name}` already exists. Remove it first or use a different URL.",
            thread_ts=thread_ts,
        )
        return

    config = MonitorConfig(
        name=name,
        type=url_type,
        url=url,
        keywords=keywords,
        check_interval_hours=interval,
        created_by=user_id,
        display_name=name,
    )
    _save_and_schedule(config)

    lines = [
        f":satellite_antenna: Monitor added: `{name}`",
        f"Type: {url_type} (auto-detected) | Interval: every {interval}h",
        f"URL: {url}",
    ]
    if keywords:
        lines.append(f"Keywords: {', '.join(keywords)}")
    lines.append("First check will run shortly.")
    say(text="\n".join(lines), thread_ts=thread_ts)


def _handle_add_search(query: str, user_id: str, say, thread_ts):
    """Add a Google News search monitor."""
    keywords, interval = _parse_keywords_and_interval(query)
    # For search, the full query is the URL and the keywords
    search_query = " ".join(keywords)
    if not search_query:
        say(text="Please provide search keywords: `monitor add search <keywords>`", thread_ts=thread_ts)
        return

    name = generate_monitor_name("search", search_query)
    existing = run_async(load_monitor(name))
    if existing:
        say(
            text=f"A monitor named `{name}` already exists. Remove it first.",
            thread_ts=thread_ts,
        )
        return

    config = MonitorConfig(
        name=name,
        type="search",
        url=search_query,
        keywords=keywords,
        check_interval_hours=interval,
        created_by=user_id,
        display_name=name,
    )
    _save_and_schedule(config)

    say(
        text=(
            f":satellite_antenna: Monitor added: `{name}`\n"
            f"Type: search (Google News) | Interval: every {interval}h\n"
            f"Query: {search_query}\n"
            f"First check will run shortly."
        ),
        thread_ts=thread_ts,
    )


def _handle_list(say, thread_ts):
    monitors = run_async(load_all_monitors())
    if not monitors:
        say(text="No monitors configured. Use `monitor add` to create one.", thread_ts=thread_ts)
        return

    from src.slack.formatters import monitor_list_blocks
    blocks = monitor_list_blocks(monitors)
    say(blocks=blocks, text=f"{len(monitors)} monitor(s)", thread_ts=thread_ts)


def _handle_remove(name, say, thread_ts):
    deleted = run_async(delete_monitor(name))
    if not deleted:
        say(text=f"Monitor `{name}` not found.", thread_ts=thread_ts)
        return

    try:
        from src.monitors.scheduler import remove_monitor_from_scheduler
        from src.scheduler.jobs import get_scheduler
        scheduler = get_scheduler()
        if scheduler:
            remove_monitor_from_scheduler(scheduler, name)
    except Exception:
        pass

    say(text=f":wastebasket: Monitor `{name}` removed.", thread_ts=thread_ts)


def _handle_pause(name, say, thread_ts):
    config = run_async(load_monitor(name))
    if not config:
        say(text=f"Monitor `{name}` not found.", thread_ts=thread_ts)
        return
    config.is_paused = True
    run_async(save_monitor(config))

    try:
        from src.monitors.scheduler import remove_monitor_from_scheduler
        from src.scheduler.jobs import get_scheduler
        scheduler = get_scheduler()
        if scheduler:
            remove_monitor_from_scheduler(scheduler, name)
    except Exception:
        pass

    say(text=f":pause_button: Monitor `{name}` paused.", thread_ts=thread_ts)


def _handle_resume(name, say, thread_ts):
    config = run_async(load_monitor(name))
    if not config:
        say(text=f"Monitor `{name}` not found.", thread_ts=thread_ts)
        return
    config.is_paused = False
    run_async(save_monitor(config))

    try:
        from src.monitors.scheduler import add_monitor_to_scheduler
        from src.scheduler.jobs import get_scheduler
        scheduler = get_scheduler()
        if scheduler:
            add_monitor_to_scheduler(scheduler, config)
    except Exception:
        pass

    say(text=f":arrow_forward: Monitor `{name}` resumed.", thread_ts=thread_ts)


def _format_check_result(name, result) -> str:
    """Format a MonitorCheckResult into a readable Slack message."""
    lines = [f":white_check_mark: *`{name}`* — fetched {result.fetched}, "
             f"new {result.new}, processed {result.processed}"]

    if not result.items:
        if result.fetched == 0:
            lines.append("_No items fetched (feed may be empty or unreachable)._")
        elif result.new == 0:
            lines.append("_All items already seen._")
        return "\n".join(lines)

    # Action emoji
    _action_icon = {
        "post+ingest": ":mega:",
        "ingest-only": ":brain:",
        "ingest-only (old)": ":calendar:",
        "skip": ":fast_forward:",
    }

    for item in result.items:
        icon = _action_icon.get(item.action, ":grey_question:")
        title = item.title if len(item.title) <= 60 else item.title[:57] + "..."
        line = (
            f"{icon} `{item.score:.2f}` {item.category} | *{title}*"
        )
        if item.summary:
            line += f"\n     _{item.summary}_"
        lines.append(line)

    # Legend — resolve threshold used for this monitor
    lines.append("")
    from src.monitors.pipeline import _DEFAULT_POST_THRESHOLD

    async def _load_threshold():
        from src.db.database import async_session as _as
        from src.db.models import BotConfig
        async with _as() as session:
            row = await session.get(BotConfig, "monitor_post_threshold")
            return float(row.value) if row and row.value else _DEFAULT_POST_THRESHOLD

    config = run_async(load_monitor(name))
    if config and config.post_threshold is not None:
        threshold = config.post_threshold
    else:
        threshold = run_async(_load_threshold())
    ingest_t = config.ingest_threshold if config and config.ingest_threshold is not None else 0.3
    lines.append(
        f"_:mega: posted (≥{threshold:.2f}) · :brain: ingested (≥{ingest_t:.2f}) · "
        ":fast_forward: skipped · :calendar: not posted (>60 days old)_"
    )
    return "\n".join(lines)


def _handle_check(name, say, thread_ts):
    config = run_async(load_monitor(name))
    if not config:
        say(text=f"Monitor `{name}` not found.", thread_ts=thread_ts)
        return

    say(text=f":hourglass_flowing_sand: Checking `{name}`...", thread_ts=thread_ts)

    from src.monitors.pipeline import run_monitor_check
    from src.slack.app import get_slack_client

    slack_client = get_slack_client()
    result = run_async(run_monitor_check(config, slack_client))
    say(text=_format_check_result(name, result), thread_ts=thread_ts)


def _handle_check_all(say, thread_ts):
    monitors = run_async(load_all_monitors())
    active = [m for m in monitors if not m.is_paused]
    if not active:
        say(text="No active monitors to check.", thread_ts=thread_ts)
        return

    say(text=f":hourglass_flowing_sand: Checking {len(active)} monitor(s)...", thread_ts=thread_ts)

    from src.monitors.pipeline import run_monitor_check
    from src.slack.app import get_slack_client

    slack_client = get_slack_client()
    all_lines: list[str] = []
    for m in active:
        try:
            result = run_async(run_monitor_check(m, slack_client))
            all_lines.append(_format_check_result(m.name, result))
        except Exception:
            logger.warning("Check failed for monitor %s", m.name, exc_info=True)
            all_lines.append(f":warning: `{m.name}` — check failed")

    say(text="\n\n".join(all_lines), thread_ts=thread_ts)


def _handle_set_channel(channel, say, thread_ts):
    from src.db.database import async_session
    from src.db.models import BotConfig

    key = "monitor_news_channel"

    async def _save():
        async with async_session() as session:
            existing = await session.get(BotConfig, key)
            if existing:
                existing.value = channel
            else:
                session.add(BotConfig(key=key, value=channel))
            await session.commit()

    run_async(_save())
    say(
        text=f":mega: Monitor news channel set to <#{channel}>.",
        thread_ts=thread_ts,
    )


def _handle_context(context_text, say, thread_ts):
    from src.db.database import async_session
    from src.db.models import BotConfig

    key = "monitor_context"

    if not context_text:
        # Show current context
        async def _load():
            async with async_session() as session:
                row = await session.get(BotConfig, key)
                return row.value if row and row.value else None

        current = run_async(_load())
        if current:
            say(
                text=f":brain: Current monitor context:\n```{current}```",
                thread_ts=thread_ts,
            )
        elif settings.monitor_context:
            say(
                text=f":brain: Monitor context (from env var):\n```{settings.monitor_context}```",
                thread_ts=thread_ts,
            )
        else:
            say(
                text=(
                    "No monitor context set. Provide a description of your team, "
                    "industry, and competitors to improve relevance scoring:\n"
                    "`monitor context We are Terna, a machine control company. "
                    "Our competitors include Trimble, Topcon, and Leica...`"
                ),
                thread_ts=thread_ts,
            )
        return

    async def _save():
        async with async_session() as session:
            existing = await session.get(BotConfig, key)
            if existing:
                existing.value = context_text
            else:
                session.add(BotConfig(key=key, value=context_text))
            await session.commit()

    run_async(_save())
    say(
        text=f":brain: Monitor context updated. This will be used for relevance scoring.\n```{context_text[:500]}```",
        thread_ts=thread_ts,
    )


def _handle_interval(name, hours, say, thread_ts):
    config = run_async(load_monitor(name))
    if not config:
        say(text=f"Monitor `{name}` not found.", thread_ts=thread_ts)
        return
    config.check_interval_hours = hours
    run_async(save_monitor(config))

    # Update scheduler
    if not config.is_paused:
        try:
            from src.monitors.scheduler import add_monitor_to_scheduler
            from src.scheduler.jobs import get_scheduler
            scheduler = get_scheduler()
            if scheduler:
                add_monitor_to_scheduler(scheduler, config)
        except Exception:
            pass

    say(text=f":gear: Monitor `{name}` interval set to every {hours}h.", thread_ts=thread_ts)


def _handle_threshold(value_str, say, thread_ts):
    from src.db.database import async_session
    from src.db.models import BotConfig

    if not value_str:
        # Show global + per-monitor thresholds
        _show_all_thresholds(say, thread_ts)
        return

    parts = value_str.strip().split()

    # "monitor threshold 0.5" — set global
    if len(parts) == 1:
        try:
            value = float(parts[0])
        except ValueError:
            # Might be a monitor name: "monitor threshold some-feed"
            _show_monitor_threshold(parts[0], say, thread_ts)
            return
        _set_global_threshold(value, say, thread_ts)
        return

    # "monitor threshold <name> <value|clear>" — per-monitor
    name = parts[0]
    action = parts[1].lower()

    if action == "clear":
        _clear_monitor_threshold(name, say, thread_ts)
        return

    # "monitor threshold <name> ingest <value>" — per-monitor ingest threshold
    if action == "ingest" and len(parts) >= 3:
        try:
            value = float(parts[2])
        except ValueError:
            say(text=f"Invalid threshold: `{parts[2]}`", thread_ts=thread_ts)
            return
        _set_monitor_threshold(name, value, "ingest", say, thread_ts)
        return

    try:
        value = float(action)
    except ValueError:
        say(
            text=f"Invalid threshold: `{action}`.\n"
                 "Usage: `monitor threshold <name> <0.0-1.0>` or `monitor threshold <name> clear`",
            thread_ts=thread_ts,
        )
        return

    _set_monitor_threshold(name, value, "post", say, thread_ts)


def _show_all_thresholds(say, thread_ts):
    from src.db.database import async_session
    from src.db.models import BotConfig

    async def _load():
        async with async_session() as session:
            row = await session.get(BotConfig, "monitor_post_threshold")
            return float(row.value) if row and row.value else None

    global_val = run_async(_load())
    monitors = run_async(load_all_monitors())

    lines = [
        f":bar_chart: *Global posting threshold:* {global_val:.2f if global_val else '0.70 (default)'}",
        f"*Global ingest threshold:* 0.30 (default)",
    ]

    custom = [m for m in monitors if m.post_threshold is not None or m.ingest_threshold is not None]
    if custom:
        lines.append("\n*Per-monitor overrides:*")
        for m in custom:
            parts = [f"`{m.name}`"]
            if m.post_threshold is not None:
                parts.append(f"post={m.post_threshold:.2f}")
            if m.ingest_threshold is not None:
                parts.append(f"ingest={m.ingest_threshold:.2f}")
            lines.append(f"  • {' '.join(parts)}")

    lines.append(
        "\nUsage:\n"
        "• `monitor threshold 0.5` — set global posting threshold\n"
        "• `monitor threshold <name> 0.5` — set per-monitor posting threshold\n"
        "• `monitor threshold <name> ingest 0.2` — set per-monitor ingest threshold\n"
        "• `monitor threshold <name> clear` — remove per-monitor override"
    )
    say(text="\n".join(lines), thread_ts=thread_ts)


def _show_monitor_threshold(name, say, thread_ts):
    config = run_async(load_monitor(name))
    if not config:
        say(text=f"Monitor `{name}` not found.", thread_ts=thread_ts)
        return
    lines = [f":bar_chart: *`{name}`* thresholds:"]
    if config.post_threshold is not None:
        lines.append(f"  Post: *{config.post_threshold:.2f}* (custom)")
    else:
        lines.append("  Post: using global default")
    if config.ingest_threshold is not None:
        lines.append(f"  Ingest: *{config.ingest_threshold:.2f}* (custom)")
    else:
        lines.append("  Ingest: using global default (0.30)")
    say(text="\n".join(lines), thread_ts=thread_ts)


def _set_global_threshold(value, say, thread_ts):
    from src.db.database import async_session
    from src.db.models import BotConfig

    if not 0.0 <= value <= 1.0:
        say(text=f"Threshold must be between 0.0 and 1.0 (got {value}).", thread_ts=thread_ts)
        return

    key = "monitor_post_threshold"

    async def _save():
        async with async_session() as session:
            existing = await session.get(BotConfig, key)
            if existing:
                existing.value = str(value)
            else:
                session.add(BotConfig(key=key, value=str(value)))
            await session.commit()

    run_async(_save())
    say(
        text=f":bar_chart: Global posting threshold set to *{value:.2f}*.",
        thread_ts=thread_ts,
    )


def _set_monitor_threshold(name, value, threshold_type, say, thread_ts):
    if not 0.0 <= value <= 1.0:
        say(text=f"Threshold must be between 0.0 and 1.0 (got {value}).", thread_ts=thread_ts)
        return

    config = run_async(load_monitor(name))
    if not config:
        say(text=f"Monitor `{name}` not found.", thread_ts=thread_ts)
        return

    if threshold_type == "ingest":
        config.ingest_threshold = value
    else:
        config.post_threshold = value
    run_async(save_monitor(config))

    label = "posting" if threshold_type == "post" else "ingest"
    say(
        text=f":bar_chart: Monitor `{name}` {label} threshold set to *{value:.2f}*.",
        thread_ts=thread_ts,
    )


def _clear_monitor_threshold(name, say, thread_ts):
    config = run_async(load_monitor(name))
    if not config:
        say(text=f"Monitor `{name}` not found.", thread_ts=thread_ts)
        return
    config.post_threshold = None
    config.ingest_threshold = None
    run_async(save_monitor(config))
    say(
        text=f":bar_chart: Monitor `{name}` thresholds cleared — using global defaults.",
        thread_ts=thread_ts,
    )
