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

# Parse: monitor add rss <url> [keyword1 keyword2] [every Nh]
_ADD_RE = re.compile(
    r"^monitor\s+add\s+(rss|search|page)\s+<?(\S+?)>?"
    r"(?:\s+(.+))?$",
    re.IGNORECASE,
)
# Parse: monitor <action> <name>
_ACTION_RE = re.compile(
    r"^monitor\s+(remove|delete|pause|resume|check)\s+(\S+)\s*$",
    re.IGNORECASE,
)
# Parse: monitor channel #channel or monitor channel <#C123|channel>
_CHANNEL_RE = re.compile(
    r"^monitor\s+channel\s+(?:<#(\w+)\|[^>]*>|#?(\S+))\s*$",
    re.IGNORECASE,
)
# Parse: monitor interval <name> <hours>
_INTERVAL_RE = re.compile(
    r"^monitor\s+interval\s+(\S+)\s+(\d+)\s*$",
    re.IGNORECASE,
)
# Parse optional "every Nh" from the tail of add commands
_EVERY_RE = re.compile(r"\s+every\s+(\d+)\s*h\s*$", re.IGNORECASE)


def handle_monitor(text: str, user_id: str, channel_id: str, say, thread_ts=None):
    """Dispatch monitor subcommands."""
    cleaned = text.strip()

    if re.match(r"^monitors?\s*$", cleaned, re.IGNORECASE) or re.match(
        r"^monitor\s+(list|status)\s*$", cleaned, re.IGNORECASE
    ):
        _handle_list(say, thread_ts)
        return

    add_match = _ADD_RE.match(cleaned)
    if add_match:
        _handle_add(add_match, user_id, say, thread_ts)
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
    if re.match(r"^monitor\s+check\s*$", cleaned, re.IGNORECASE):
        _handle_check_all(say, thread_ts)
        return

    channel_match = _CHANNEL_RE.match(cleaned)
    if channel_match:
        channel = channel_match.group(1) or channel_match.group(2)
        _handle_set_channel(channel, say, thread_ts)
        return

    interval_match = _INTERVAL_RE.match(cleaned)
    if interval_match:
        name = interval_match.group(1)
        hours = int(interval_match.group(2))
        _handle_interval(name, hours, say, thread_ts)
        return

    say(
        text=(
            "Usage:\n"
            "• `monitor add rss <url> [keywords] [every Nh]`\n"
            "• `monitor add search <keywords> [every Nh]`\n"
            "• `monitor add page <url> [keywords] [every Nh]`\n"
            "• `monitor list`\n"
            "• `monitor check [name]`\n"
            "• `monitor pause/resume <name>`\n"
            "• `monitor remove <name>`\n"
            "• `monitor channel #channel`\n"
            "• `monitor interval <name> <hours>`"
        ),
        thread_ts=thread_ts,
    )


def _handle_add(match, user_id, say, thread_ts):
    monitor_type = match.group(1).lower()
    url_or_query = match.group(2)
    rest = (match.group(3) or "").strip()

    # Map "page" -> "web_page"
    if monitor_type == "page":
        monitor_type = "web_page"

    # Extract "every Nh" from rest
    interval = settings.monitor_default_interval_hours
    every_match = _EVERY_RE.search(rest)
    if every_match:
        interval = int(every_match.group(1))
        rest = _EVERY_RE.sub("", rest).strip()

    # Remaining text is keywords
    keywords = rest.split() if rest else []

    # For search type, url_or_query is the first keyword; combine with rest
    if monitor_type == "search":
        query_parts = [url_or_query] + keywords
        url_or_query = " ".join(query_parts)
        keywords = query_parts  # keywords = the search terms

    name = generate_monitor_name(monitor_type, url_or_query)

    # Check for duplicate name
    existing = run_async(load_monitor(name))
    if existing:
        say(
            text=f"A monitor named `{name}` already exists. Remove it first or use a different URL.",
            thread_ts=thread_ts,
        )
        return

    config = MonitorConfig(
        name=name,
        type=monitor_type,
        url=url_or_query,
        keywords=keywords,
        check_interval_hours=interval,
        created_by=user_id,
        display_name=name,
    )
    run_async(save_monitor(config))

    # Add to running scheduler
    try:
        from src.monitors.scheduler import add_monitor_to_scheduler
        from src.scheduler.jobs import get_scheduler
        scheduler = get_scheduler()
        if scheduler:
            add_monitor_to_scheduler(scheduler, config)
    except Exception:
        logger.debug("Could not add monitor to scheduler (may not be running)")

    type_label = "search" if monitor_type == "search" else monitor_type
    say(
        text=(
            f":satellite_antenna: Monitor added: `{name}`\n"
            f"Type: {type_label} | Interval: every {interval}h\n"
            f"URL/Query: {url_or_query}\n"
            f"Keywords: {', '.join(keywords) if keywords else '(none)'}\n"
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


def _handle_check(name, say, thread_ts):
    config = run_async(load_monitor(name))
    if not config:
        say(text=f"Monitor `{name}` not found.", thread_ts=thread_ts)
        return

    say(text=f":hourglass_flowing_sand: Checking `{name}`...", thread_ts=thread_ts)

    from src.monitors.pipeline import run_monitor_check
    from src.slack.app import get_slack_client

    slack_client = get_slack_client()
    count = run_async(run_monitor_check(config, slack_client))
    say(text=f":white_check_mark: Check complete for `{name}`: {count} new item(s).", thread_ts=thread_ts)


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
    total = 0
    for m in active:
        try:
            count = run_async(run_monitor_check(m, slack_client))
            total += count
        except Exception:
            logger.warning("Check failed for monitor %s", m.name, exc_info=True)

    say(text=f":white_check_mark: All checks complete: {total} new item(s) total.", thread_ts=thread_ts)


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
