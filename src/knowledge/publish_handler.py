"""Slack command handler for document publishing to SharePoint."""

import logging
import re

from src.async_loop import run_async

logger = logging.getLogger(__name__)

# doc publish <topic> [to <folder>]
_PUBLISH_RE = re.compile(
    r"^doc(?:ument)?\s+(?:publish|generate|create)\s+(.+?)(?:\s+to\s+(.+?))?\s*$",
    re.IGNORECASE,
)
# doc refresh <topic>
_REFRESH_RE = re.compile(
    r"^doc(?:ument)?\s+(?:refresh|update)\s+(.+?)\s*$",
    re.IGNORECASE,
)
# doc list
_LIST_RE = re.compile(
    r"^doc(?:ument)?\s+list\s*$",
    re.IGNORECASE,
)
# doc remove <topic>
_REMOVE_RE = re.compile(
    r"^doc(?:ument)?\s+(?:remove|delete)\s+(.+?)\s*$",
    re.IGNORECASE,
)
# doc auto <topic> [every Nh]
_AUTO_RE = re.compile(
    r"^doc(?:ument)?\s+auto\s+(.+?)(?:\s+every\s+(\d+)h)?\s*$",
    re.IGNORECASE,
)


def handle_publish_doc(text: str, user_id: str, channel_id: str, say, thread_ts: str | None):
    """Route doc subcommands to the appropriate handler."""
    from src.slack.formatters import error_block

    def _say_blocks(blocks, fallback=" "):
        say(blocks=blocks, text=fallback, thread_ts=thread_ts)

    m = _PUBLISH_RE.match(text)
    if m:
        _handle_publish(m.group(1).strip(), m.group(2), user_id, say, thread_ts)
        return

    m = _REFRESH_RE.match(text)
    if m:
        _handle_publish(m.group(1).strip(), None, user_id, say, thread_ts, force=True)
        return

    if _LIST_RE.match(text):
        _handle_list(say, thread_ts)
        return

    m = _REMOVE_RE.match(text)
    if m:
        _handle_remove(m.group(1).strip(), say, thread_ts)
        return

    m = _AUTO_RE.match(text)
    if m:
        _handle_auto(m.group(1).strip(), m.group(2), say, thread_ts)
        return

    _say_blocks(error_block(
        "Unknown doc command. Try: `doc publish <topic>`, `doc list`, "
        "`doc refresh <topic>`, `doc auto <topic>`, `doc remove <topic>`"
    ))


def _handle_publish(topic: str, folder: str | None, user_id: str, say, thread_ts: str | None, force: bool = False):
    from src.knowledge.publish import publish_document
    from src.slack.formatters import error_block

    action = "Re-generating" if force else "Publishing"
    say(text=f":page_facing_up: {action} *{topic}*...", thread_ts=thread_ts)

    try:
        result = run_async(publish_document(
            topic=topic,
            user_id=user_id,
            folder=folder.strip() if folder else None,
            force=force,
        ))
    except Exception:
        logger.exception("Failed to publish document '%s'", topic)
        say(blocks=error_block("Document publishing failed unexpectedly."), text=" ", thread_ts=thread_ts)
        return

    if result.error:
        say(blocks=error_block(result.error), text=" ", thread_ts=thread_ts)
        return

    if not result.was_updated:
        say(
            text=f":page_facing_up: *{result.topic}* — no new knowledge since last publish.",
            thread_ts=thread_ts,
        )
        return

    link = f"<{result.web_url}|View on SharePoint>" if result.web_url else ""
    say(
        text=(
            f":white_check_mark: *Document published: {result.topic}*\n"
            f"{link}\n"
            f"{result.learning_count} learnings included"
        ),
        thread_ts=thread_ts,
    )


def _handle_list(say, thread_ts: str | None):
    from src.knowledge.publish import list_published_documents

    docs = run_async(list_published_documents())
    if not docs:
        say(text="No documents published yet. Use `doc publish <topic>` to get started.", thread_ts=thread_ts)
        return

    lines = ["*Published Documents:*\n"]
    for doc in docs:
        link = f"<{doc.web_url}|{doc.topic}>" if doc.web_url else doc.topic
        date_str = doc.last_published.strftime("%Y-%m-%d %H:%M") if doc.last_published else ""
        auto = " :arrows_counterclockwise:" if doc.auto_refresh else ""
        lines.append(f"• {link} — {date_str}{auto}")

    say(text="\n".join(lines), thread_ts=thread_ts)


def _handle_remove(topic: str, say, thread_ts: str | None):
    from src.knowledge.publish import remove_published_document

    removed = run_async(remove_published_document(topic))
    if removed:
        say(
            text=f":wastebasket: Stopped tracking *{topic}*. The file on SharePoint was not deleted.",
            thread_ts=thread_ts,
        )
    else:
        say(text=f"No published document found matching *{topic}*.", thread_ts=thread_ts)


def _handle_auto(topic: str, interval_str: str | None, say, thread_ts: str | None):
    from src.knowledge.publish import set_auto_refresh

    interval = int(interval_str) if interval_str else 24
    doc = run_async(set_auto_refresh(topic, enabled=True, interval_hours=interval))
    if doc:
        say(
            text=f":arrows_counterclockwise: Auto-refresh enabled for *{topic}* (every {interval}h).",
            thread_ts=thread_ts,
        )
    else:
        say(
            text=f"No published document found matching *{topic}*. Publish it first with `doc publish {topic}`.",
            thread_ts=thread_ts,
        )
