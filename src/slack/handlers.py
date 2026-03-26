import asyncio
import json
import logging
import re
import uuid

from slack_bolt import App

from src.knowledge.actions import extract_action_points
from src.knowledge.reminders import (
    cancel_reminder,
    create_reminder,
    list_user_reminders,
    parse_reminder,
)
from src.knowledge.crud import (
    count_learnings,
    list_learnings_sync,
    resolve_learning_id,
    soft_delete_learning_sync,
    update_learning_sync,
)
from src.knowledge.ingestion import ingest_learning, ingest_messages
from src.knowledge.intent import classify_intent
from src.knowledge.listening import is_listening, set_listening
from src.knowledge.retrieval import (
    answer_db_question,
    answer_question,
    catchup,
    discover_relationships,
)
from src.slack import app as slack_app_module
from src.slack.formatters import (
    action_points_blocks,
    answer_blocks,
    db_result_blocks,
    error_block,
    goal_progress_blocks,
    help_blocks,
    learning_confirmation,
    learning_list_blocks,
)

logger = logging.getLogger(__name__)

# Regex to strip bot mention from message text
BOT_MENTION_RE = re.compile(r"<@[A-Z0-9]+>\s*")
# Regex patterns for commands
UPDATE_RE = re.compile(r'update\s+learning\s+([a-f0-9-]+)\s+"(.+)"', re.IGNORECASE)
DELETE_RE = re.compile(r"delete\s+learning\s+([a-f0-9-]+)", re.IGNORECASE)
SEARCH_RE = re.compile(r'(?:list|search)\s+learnings?\s+about\s+"?(.+?)"?\s*$', re.IGNORECASE)
CATCHUP_RE = re.compile(r'catch\s*(?:me\s+)?up\s+(?:on\s+)?"?(.+?)"?\s*$', re.IGNORECASE)
CONNECT_RE = re.compile(
    r"what\s+connects?\s+(.+?)\s+(?:to|and|with)\s+(.+?)[\?\s]*$", re.IGNORECASE
)
MEETING_PREP_RE = re.compile(
    r"(?:prep(?:are)?|meeting\s+prep)\s+(?:for\s+)?(?:the\s+)?(?:meeting|call)?\s*(?:with|about|for)?\s*(.+?)$",
    re.IGNORECASE,
)
CREATE_DEVOPS_RE = re.compile(
    r"^(?:create|make|add|new|open|file|log|raise)\s+(?:an?\s+)?(?:new\s+)?(task|bug|issue|user\s*story|feature)(?:\s+in\s+(\S+))?\s*:\s*(.+)$",
    re.IGNORECASE | re.DOTALL,
)


def _clean_message(text: str) -> str:
    return BOT_MENTION_RE.sub("", text).strip()


def _get_permalink(client, channel_id: str, message_ts: str) -> str | None:
    """Get a Slack permalink for a message. Returns None on failure."""
    try:
        result = client.chat_getPermalink(channel=channel_id, message_ts=message_ts)
        return result.get("permalink")
    except Exception:
        logger.debug("Could not get permalink for %s/%s", channel_id, message_ts)
        return None


def _resolve_user_name(client, user_id: str) -> str | None:
    """Resolve a Slack user ID to their display name."""
    try:
        result = client.users_info(user=user_id)
        user = result.get("user", {})
        profile = user.get("profile", {})
        return profile.get("display_name") or profile.get("real_name") or user.get("name")
    except Exception:
        logger.debug("Could not resolve user name for %s", user_id)
        return None


def _say_blocks(say, blocks: list[dict], thread_ts: str | None = None, fallback: str = " "):
    # Slack limits: 50 blocks per message. Split into multiple messages if needed.
    max_blocks = 50
    if len(blocks) <= max_blocks:
        say(blocks=blocks, text=fallback, thread_ts=thread_ts)
    else:
        for i in range(0, len(blocks), max_blocks):
            say(blocks=blocks[i : i + max_blocks], text=fallback, thread_ts=thread_ts)


def _run_async(coro):
    from src.async_loop import run_async
    return run_async(coro)


def _should_reply_in_thread(event: dict, client) -> bool:
    """Check if the bot should reply to a thread message without @mention.

    Returns True when:
    - The bot has previously replied in the thread
    - At most 1 human user (besides the bot) has posted, so the conversation
      is still 1-on-1 with the bot. If a second human joins, the bot stays quiet.
    """
    channel = event.get("channel", "")
    thread_ts = event.get("thread_ts", "")
    if not channel or not thread_ts:
        return False

    # Skip messages that already @mention the bot (handled by app_mention)
    raw_text = event.get("text", "")
    if BOT_MENTION_RE.search(raw_text):
        return False

    try:
        result = client.conversations_replies(
            channel=channel, ts=thread_ts, limit=50
        )
        messages = result.get("messages", [])
    except Exception:
        logger.debug("Could not fetch thread replies for continuation check")
        return False

    bot_id = slack_app_module.bot_user_id
    bot_participated = False
    human_users: set[str] = set()

    for msg in messages:
        # Bot messages have bot_id or come from the bot user
        if msg.get("bot_id") or msg.get("user") == bot_id:
            bot_participated = True
        elif not msg.get("subtype"):
            user = msg.get("user", "")
            if user:
                human_users.add(user)

    if not bot_participated:
        return False

    # More than 1 human in the thread → 3-way conversation, stay quiet
    if len(human_users) > 1:
        logger.info(
            "Thread %s has %d human users — skipping auto-reply",
            thread_ts, len(human_users),
        )
        return False

    return True


def _get_thread_context(event: dict, client) -> str | None:
    """Fetch prior thread messages to build conversation context for the LLM.

    Returns a formatted string of the conversation history, or None if not in a thread.
    """
    channel = event.get("channel", "")
    thread_ts = event.get("thread_ts")
    current_ts = event.get("ts")
    if not channel or not thread_ts:
        return None

    try:
        result = client.conversations_replies(
            channel=channel, ts=thread_ts, limit=20
        )
        messages = result.get("messages", [])
    except Exception:
        logger.debug("Could not fetch thread for context")
        return None

    bot_id = slack_app_module.bot_user_id
    lines = []
    for msg in messages:
        # Skip the current message (we already have it)
        if msg.get("ts") == current_ts:
            continue
        if msg.get("subtype"):
            continue

        text = (msg.get("text") or "").strip()
        if not text:
            continue

        # Clean bot mentions from text
        text = BOT_MENTION_RE.sub("", text).strip()
        if not text:
            continue

        if msg.get("bot_id") or msg.get("user") == bot_id:
            lines.append(f"Bot: {text}")
        else:
            lines.append(f"User: {text}")

    if not lines:
        return None

    # Cap context to avoid blowing up prompt size
    context = "\n".join(lines)
    if len(context) > 4000:
        context = context[-4000:]
    return context


def register_handlers(app: App):
    @app.event("app_mention")
    def handle_mention(event, say, client):
        _handle_message(event, say, client, scope="global")

    @app.event("message")
    def handle_message(event, say, client):
        if event.get("channel_type") == "im":
            _handle_message(event, say, client, scope="private")
            return

        # Coding session thread interception — takes priority over normal thread continuation
        if event.get("thread_ts") and not event.get("bot_id") and not event.get("subtype"):
            text = _clean_message(event.get("text", ""))
            if text and _check_and_handle_coding_reply(
                text, event.get("user", ""), event.get("channel", ""),
                say, event["thread_ts"],
            ):
                return

        # Thread continuation — respond without @mention if the bot
        # already participated and the conversation is 1-on-1 with the user
        if event.get("thread_ts") and not event.get("bot_id") and not event.get("subtype"):
            if _should_reply_in_thread(event, client):
                _handle_message(event, say, client, scope="global")
                return

        # Passive channel listening — silently ingest if enabled
        if event.get("channel_type") in ("channel", "group", None):
            _handle_passive_listen(event, client)

    @app.action("learning_details")
    def handle_learning_details(ack, body, say):
        ack()
        # Details button clicked - could expand in future
        learning_id = body["actions"][0]["value"]
        say(f"Learning ID: `{learning_id}`")

    @app.event("reaction_added")
    def handle_reaction(event, client):
        reaction = event.get("reaction", "")
        item = event.get("item", {})
        if reaction == "white_check_mark":
            _handle_thread_save_reaction(event, item, client)
        elif reaction in ("+1", "thumbsup"):
            _log_feedback(item, 1)
        elif reaction in ("-1", "thumbsdown"):
            _log_feedback(item, -1)


def _handle_message(event: dict, say, client, scope: str):
    # Skip bot's own messages and message subtypes (edits, joins, etc.)
    if event.get("bot_id") or event.get("subtype"):
        return

    raw_text = event.get("text", "")
    text = _clean_message(raw_text)
    user_id = event.get("user", "")
    channel_id = event.get("channel", "")
    thread_ts = event.get("thread_ts") or event.get("ts")
    msg_ts = event.get("ts")

    if not text:
        return

    # Allow DM users to override scope with a "global:" / "public:" prefix
    if scope == "private" and re.match(r"^(global|public)\s*:\s*", text, re.IGNORECASE):
        scope = "global"
        text = re.sub(r"^(global|public)\s*:\s*", "", text, flags=re.IGNORECASE).strip()

    logger.info("Processing message from %s: %s", user_id, text[:100])

    intent = classify_intent(text)
    logger.info("Intent: %s", intent)

    try:
        if intent == "GREETING":
            name = slack_app_module.bot_name
            say(text=f"Hey! I'm {name} — your team's knowledge bot. Tell me something to remember, or ask me a question!", thread_ts=thread_ts)

        elif intent == "THANKS":
            say(text="You're welcome! :thumbsup:", thread_ts=thread_ts)

        elif intent == "COMMAND:HELP":
            _say_blocks(say, help_blocks(slack_app_module.bot_name), thread_ts, f"{slack_app_module.bot_name} Help")

        elif intent == "COMMAND:STATS":
            _handle_stats(user_id, say, thread_ts)

        elif intent == "COMMAND:SOURCES":
            _handle_sources(say, thread_ts)

        elif intent == "COMMAND:LIST":
            _handle_list(text, user_id, channel_id, say, thread_ts)

        elif intent == "COMMAND:SEARCH":
            _handle_search(text, user_id, channel_id, say, thread_ts)

        elif intent == "COMMAND:UPDATE":
            _handle_update(text, user_id, say, thread_ts)

        elif intent == "COMMAND:DELETE":
            _handle_delete(text, user_id, say, thread_ts)

        elif intent == "COMMAND:CATCHUP":
            _handle_catchup(text, user_id, channel_id, say, thread_ts)

        elif intent == "COMMAND:REMIND":
            _handle_remind(event, text, user_id, channel_id, say, client, thread_ts)

        elif intent == "COMMAND:ACTION_POINTS":
            _handle_action_points(event, user_id, channel_id, scope, say, client, thread_ts)

        elif intent == "COMMAND:LEARN_THREAD":
            _handle_learn_thread(event, user_id, channel_id, scope, say, client, thread_ts)

        elif intent == "COMMAND:LEARN_URL":
            _handle_learn_url(text, user_id, channel_id, scope, say, client, thread_ts)

        elif intent == "COMMAND:LISTEN":
            _handle_listen(channel_id, say, thread_ts)

        elif intent == "COMMAND:STOP_LISTEN":
            _handle_stop_listen(channel_id, say, thread_ts)

        elif intent == "COMMAND:EXPORT":
            _handle_export(user_id, say, thread_ts)

        elif intent == "COMMAND:DIGEST":
            _handle_digest(text, channel_id, say, thread_ts)

        elif intent == "COMMAND:CREATE_DEVOPS":
            _handle_create_devops(text, user_id, say, thread_ts)

        elif intent == "COMMAND:GOAL_TRACK":
            _handle_goal_track(text, say, thread_ts)

        elif intent == "COMMAND:PR_STATUS":
            _handle_pr_status(text, say, thread_ts)

        elif intent == "COMMAND:MEETING_PREP":
            _handle_meeting_prep(text, user_id, channel_id, say, thread_ts)

        elif intent == "COMMAND:MONITOR":
            from src.monitors.handler import handle_monitor
            handle_monitor(text, user_id, channel_id, say, thread_ts)

        elif intent == "COMMAND:SCHEDULED_TASK":
            from src.tasks.handler import handle_task
            handle_task(text, user_id, channel_id, say, thread_ts)

        elif intent == "COMMAND:CODING_TASK":
            from src.coding.handler import handle_coding_task
            handle_coding_task(text, user_id, channel_id, say, thread_ts)

        elif intent == "COMMAND:PUBLISH_DOC":
            from src.knowledge.publish_handler import handle_publish_doc
            handle_publish_doc(text, user_id, channel_id, say, thread_ts)

        elif intent == "COMMAND:QUERY_DB":
            handled = _try_db_question(text, user_id, channel_id, say, thread_ts)
            if not handled:
                say(text="No external databases configured, or database name not found.", thread_ts=thread_ts)

        elif intent == "QUESTION":
            _handle_question(text, user_id, channel_id, say, thread_ts, event, client)

        else:
            # Default: treat as a learning (LEARNING, UNKNOWN, or anything else)
            # Strip meta-instructions like "can you save that?" from the learning text
            from src.knowledge.intent import strip_learning_meta
            learning_text = strip_learning_meta(text)
            _handle_learning(learning_text, user_id, channel_id, msg_ts, scope, say, thread_ts, client)

    except Exception:
        logger.exception("Error handling message")
        _say_blocks(say, error_block("Something went wrong. Please try again."), thread_ts, "Error")


_CODING_FINALIZE_RE = re.compile(
    r"^(create\s+(the\s+)?pr|looks?\s+good|ship\s+it|lgtm|finalize|done|merge\s+it)\s*[.!]?\s*$",
    re.IGNORECASE,
)
_CODING_CANCEL_RE = re.compile(
    r"^(cancel|abort|stop|nevermind|never\s+mind)\s*[.!]?\s*$",
    re.IGNORECASE,
)


def _check_and_handle_coding_reply(
    text: str, user_id: str, channel_id: str, say, thread_ts: str,
) -> bool:
    """Check if this thread has an active coding session and handle the reply.

    Returns True if a coding session was found and handled, False otherwise.
    """
    from src.coding.pipeline import get_active_session

    session = _run_async(get_active_session(channel_id, thread_ts))
    if not session:
        return False

    logger.info(
        "Coding session reply in thread %s: %s (WI#%d)",
        thread_ts, text[:80], session.work_item_id,
    )

    if _CODING_FINALIZE_RE.match(text.strip()):
        _handle_coding_finalize(channel_id, thread_ts, say)
    elif _CODING_CANCEL_RE.match(text.strip()):
        _handle_coding_cancel(channel_id, thread_ts, say)
    else:
        _handle_coding_resume(text, channel_id, thread_ts, say)

    return True


def _handle_coding_resume(text: str, channel_id: str, thread_ts: str, say):
    """Resume a coding session with the user's reply."""
    from src.coding.pipeline import resume_coding_session

    say(text=":hourglass_flowing_sand: Resuming Claude Code...", thread_ts=thread_ts)

    result = _run_async(resume_coding_session(channel_id, thread_ts, text))

    if result.status == "waiting_for_reply":
        say(text=result.claude_output or "Claude Code has more questions.", thread_ts=thread_ts)
    elif result.status == "complete_pending_pr":
        say(
            text=(
                ":white_check_mark: Claude Code is done! "
                "Reply *\"create PR\"* to create a draft PR, or *\"cancel\"* to discard."
            ),
            thread_ts=thread_ts,
        )
    elif result.status == "error":
        say(text=f":x: Error: {result.error_message}", thread_ts=thread_ts)
    else:
        say(text=f"Session status: {result.status}", thread_ts=thread_ts)


def _handle_coding_finalize(channel_id: str, thread_ts: str, say):
    """Finalize a coding session — commit, push, create PR."""
    from src.coding.pipeline import finalize_coding_session

    say(text=":hourglass_flowing_sand: Creating PR...", thread_ts=thread_ts)

    result = _run_async(finalize_coding_session(channel_id, thread_ts))

    if result.status == "success":
        text = (
            f":white_check_mark: *PR created for #{result.work_item_id} {result.work_item_title}*\n"
            f"Branch: `{result.branch_name}` | Files: {result.files_changed}"
        )
        if result.pr_url:
            text += f"\nDraft PR: {result.pr_url}"
        say(text=text, thread_ts=thread_ts)
    elif result.status == "no_changes":
        say(
            text=f":grey_question: No file changes to commit for #{result.work_item_id}.",
            thread_ts=thread_ts,
        )
    else:
        say(text=f":x: Failed to create PR: {result.error_message}", thread_ts=thread_ts)


def _handle_coding_cancel(channel_id: str, thread_ts: str, say):
    """Cancel a coding session."""
    from src.coding.pipeline import cancel_coding_session

    result = _run_async(cancel_coding_session(channel_id, thread_ts))

    if result.status == "cancelled":
        say(
            text=f":stop_sign: Coding session cancelled for #{result.work_item_id} {result.work_item_title}.",
            thread_ts=thread_ts,
        )
    else:
        say(text=f":x: Failed to cancel: {result.error_message}", thread_ts=thread_ts)


def _handle_remind(event, text, user_id, channel_id, say, client, thread_ts):
    """Set, list, or cancel reminders."""
    # Sub-commands: list / cancel
    list_match = re.match(r"^(?:list|show|my)\s+reminders?", text, re.IGNORECASE)
    cancel_match = re.match(r"^cancel\s+reminder\s+(\S+)", text, re.IGNORECASE)

    if list_match:
        _handle_list_reminders(user_id, say, thread_ts)
        return
    if cancel_match:
        _handle_cancel_reminder(cancel_match.group(1), user_id, say, thread_ts)
        return

    # Detect channel target: "remind here/channel/us/everyone"
    target = "dm"
    channel_match = re.match(
        r"^remind\s+(?:here|channel|us|everyone)\s*", text, re.IGNORECASE
    )
    if channel_match:
        target = "channel"
        body = text[channel_match.end():].strip()
    else:
        # Strip "remind me" prefix before parsing
        body = re.sub(r"^remind\s+me\s*", "", text, flags=re.IGNORECASE).strip()

    parsed = parse_reminder(body)

    if parsed.delay is None:
        say(
            text="I couldn't find a time in your reminder. Try:\n"
                 "_Personal (DM):_\n"
                 "- `remind me in 30 minutes to check the deploy`\n"
                 "- `remind me tomorrow to follow up with Acme`\n"
                 "- `remind me the 12th every month to send the invoice`\n"
                 "- `remind me every Monday about the standup`\n"
                 "_Channel (posted here):_\n"
                 "- `remind here every Monday about the standup`\n"
                 "- `remind channel the 1st every month about the report`\n"
                 "- `remind everyone daily at 9 to check the dashboard`",
            thread_ts=thread_ts,
        )
        return

    reminder_text = parsed.text
    if not reminder_text:
        reminder_text = "You asked to be reminded about this message."

    source_url = _get_permalink(
        client, channel_id, event.get("thread_ts") or event.get("ts", "")
    )

    reminder = _run_async(
        create_reminder(
            user_id=user_id,
            reminder_text=reminder_text,
            delay=parsed.delay,
            channel_id=channel_id,
            thread_ts=event.get("thread_ts"),
            source_url=source_url,
            recurrence=parsed.recurrence,
            target=target,
        )
    )

    remind_at = reminder.remind_at.strftime("%Y-%m-%d %H:%M UTC")
    target_label = "this channel" if target == "channel" else "you (DM)"
    if parsed.recurrence:
        say(
            text=f":alarm_clock: Got it! Recurring reminder set — {parsed.recurrence_display}.\n"
                 f"Target: *{target_label}* | First reminder: *{remind_at}*\n"
                 f"Reminder: _{reminder_text}_\n"
                 f"Cancel with: `cancel reminder {str(reminder.id)[:8]}`",
            thread_ts=thread_ts,
        )
    else:
        say(
            text=f":alarm_clock: Got it! I'll remind {target_label} at *{remind_at}*.\n"
                 f"Reminder: _{reminder_text}_",
            thread_ts=thread_ts,
        )


def _handle_list_reminders(user_id, say, thread_ts):
    """List active reminders for the user."""
    reminders = _run_async(list_user_reminders(user_id))
    if not reminders:
        say(text="You have no active reminders.", thread_ts=thread_ts)
        return

    lines = ["*Your active reminders:*\n"]
    for r in reminders:
        short_id = str(r.id)[:8]
        remind_at = r.remind_at.strftime("%Y-%m-%d %H:%M UTC")
        target_icon = ":hash:" if getattr(r, "target", "dm") == "channel" else ":envelope:"
        line = f"• `{short_id}` {target_icon} _{r.reminder_text}_"
        if r.recurrence:
            from src.knowledge.reminders import _recurrence_display
            line += f" :repeat: {_recurrence_display(r.recurrence)}"
        else:
            line += f" — {remind_at}"
        lines.append(line)

    lines.append(f"\nCancel with: `cancel reminder <id>`")
    say(text="\n".join(lines), thread_ts=thread_ts)


def _handle_cancel_reminder(id_prefix, user_id, say, thread_ts):
    """Cancel a reminder by short ID."""
    from src.knowledge.reminders import cancel_reminder as _cancel
    from src.db.database import async_session as _async_session
    from src.db.models import Reminder as _Reminder
    from sqlalchemy import select as _select

    # Resolve short ID to full UUID
    async def _resolve_and_cancel():
        async with _async_session() as session:
            result = await session.execute(
                _select(_Reminder).where(
                    _Reminder.user_id == user_id,
                    _Reminder.is_delivered.is_(False),
                )
            )
            reminders = list(result.scalars().all())

        for r in reminders:
            if str(r.id).startswith(id_prefix):
                success = await _cancel(r.id, user_id)
                return r if success else None
        return None

    result = _run_async(_resolve_and_cancel())
    if result:
        say(
            text=f":white_check_mark: Cancelled reminder: _{result.reminder_text}_",
            thread_ts=thread_ts,
        )
    else:
        say(
            text=f"Couldn't find an active reminder starting with `{id_prefix}`. "
                 f"Use `list reminders` to see your reminders.",
            thread_ts=thread_ts,
        )


_LEARNING_FOLLOWUP_MIN_LENGTH = 150  # Only ask follow-ups for substantial learnings


def _handle_learning(text, user_id, channel_id, msg_ts, scope, say, thread_ts, client=None):
    say(text=":hourglass_flowing_sand: Processing your learning...", thread_ts=thread_ts)

    author_name = _resolve_user_name(client, user_id) if client else None
    source_url = _get_permalink(client, channel_id, msg_ts) if client and msg_ts else None

    learning = _run_async(
        ingest_learning(
            text=text,
            author_id=user_id,
            author_name=author_name,
            channel_id=channel_id,
            source_msg_ts=msg_ts,
            source_url=source_url,
            scope=scope,
        )
    )
    summary = text if len(text) <= 100 else text[:97] + "..."
    _say_blocks(say, learning_confirmation(learning, summary), thread_ts, f"Learned: {summary}")

    # Ask follow-up questions for substantial learnings to encourage detail
    if len(text) >= _LEARNING_FOLLOWUP_MIN_LENGTH:
        try:
            from src.knowledge.followup import generate_follow_up_questions

            questions = _run_async(generate_follow_up_questions(text))
            if questions:
                follow_up = ":thinking_face: *Want to add more detail?*\n"
                follow_up += "\n".join(f"• {q}" for q in questions)
                say(text=follow_up, thread_ts=thread_ts or msg_ts)
        except Exception:
            logger.debug("Follow-up question generation failed", exc_info=True)


def _handle_question(text, user_id, channel_id, say, thread_ts, event=None, client=None):
    # Build thread conversation context if we're in a thread
    thread_context = None
    if event and client and event.get("thread_ts"):
        thread_context = _get_thread_context(event, client)

    # Check for relationship query
    connect_match = CONNECT_RE.search(text)
    if connect_match:
        entity_a = connect_match.group(1).strip()
        entity_b = connect_match.group(2).strip()
        say(text=":mag: Searching for connections...", thread_ts=thread_ts)
        answer = _run_async(discover_relationships(entity_a, entity_b, user_id, channel_id))
        _say_blocks(say, answer_blocks(answer), thread_ts, answer)
        return

    # "kb:" prefix forces knowledge base search, skipping external DB/DevOps
    force_kb = False
    kb_text = text
    kb_prefix_match = re.match(r"^(kb|knowledge)\s*:\s*(.+)$", text, re.IGNORECASE)
    if kb_prefix_match:
        force_kb = True
        kb_text = kb_prefix_match.group(2).strip()
        logger.info("Forced knowledge base search (kb: prefix)")

    if not force_kb:
        # Try external database routing
        db_result = _try_db_question(text, user_id, channel_id, say, thread_ts)
        if db_result:
            return

        # Try Azure DevOps routing
        devops_result = _try_devops_question(text, user_id, channel_id, say, thread_ts)
        if devops_result:
            return

    with_sources = "with sources" in kb_text.lower()
    cleaned = kb_text.lower().replace("with sources", "").strip()

    say(text=":mag: Searching the knowledge base...", thread_ts=thread_ts)
    answer = _run_async(
        answer_question(
            question=cleaned if cleaned != kb_text.lower() else kb_text,
            user_id=user_id,
            channel_id=channel_id,
            with_sources=with_sources,
            thread_context=thread_context,
        )
    )
    _say_blocks(say, answer_blocks(answer), thread_ts, answer)


def _try_db_question(text, user_id, channel_id, say, thread_ts) -> bool:
    """Try to answer from external databases. Returns True if handled."""
    from src.external_db import get_configs as get_ext_db_configs
    from src.external_db.router import route_question
    from src.external_db.schema import get_schema
    from src.external_db.sql_generator import generate_sql, generate_sql_retry
    from src.external_db.sql_validator import SqlValidationError, validate_and_fix
    from src.external_db.executor import execute_query

    configs = get_ext_db_configs()
    if not configs:
        logger.info("External DB: no configs loaded — skipping DB query")
        return False

    logger.info(
        "External DB: %d config(s) available: %s",
        len(configs), [c.name for c in configs],
    )

    matched, cleaned_question = route_question(text, configs)
    if not matched:
        logger.info("External DB: no keyword match — falling through to knowledge base")
        return False

    # Use the top-scoring database
    config = matched[0]
    logger.info("External DB: routed to '%s' (%s)", config.name, config.display_name)
    say(text=f":floppy_disk: Querying {config.display_name}...", thread_ts=thread_ts)

    try:
        schema_ddl = _run_async(get_schema(config))
    except Exception:
        logger.exception("External DB: schema discovery failed for %s", config.name)
        _say_blocks(say, error_block(f"Could not connect to {config.display_name}. External database may be unavailable."), thread_ts)
        return True

    if not schema_ddl:
        logger.warning("External DB: empty schema for %s — cannot generate SQL", config.name)
        _say_blocks(say, error_block(f"Could not connect to {config.display_name}. External database may be unavailable."), thread_ts)
        return True

    logger.info("External DB: schema loaded for %s (%d chars)", config.name, len(schema_ddl))

    # Generate SQL
    sql = _run_async(generate_sql(cleaned_question, schema_ddl, config.description))
    if not sql:
        logger.warning("External DB: LLM failed to generate SQL for '%s' — falling through to knowledge base", cleaned_question[:100])
        return False

    logger.info("External DB: generated SQL:\n%s", sql)

    # Validate
    try:
        sql = validate_and_fix(sql, max_rows=config.max_rows, exclude_tables=config.exclude_tables)
        logger.info("External DB: validated SQL:\n%s", sql)
    except SqlValidationError as e:
        logger.warning("External DB: validation blocked query for %s: %s — falling through to knowledge base\nSQL was:\n%s", config.name, e, sql)
        return False

    # Execute
    result = _run_async(execute_query(sql, config))
    logger.info(
        "External DB: query result — rows=%d, error=%s",
        result.row_count, result.error,
    )

    # Retry once on SQL error
    if result.error and "timed out" not in result.error:
        logger.info("External DB: retrying with error feedback: %s", result.error[:200])
        retry_sql = _run_async(
            generate_sql_retry(cleaned_question, schema_ddl, config.description, sql, result.error)
        )
        if retry_sql:
            logger.info("External DB: retry SQL: %s", retry_sql[:200])
            try:
                retry_sql = validate_and_fix(retry_sql, max_rows=config.max_rows, exclude_tables=config.exclude_tables)
                result = _run_async(execute_query(retry_sql, config))
                logger.info("External DB: retry result — rows=%d, error=%s", result.row_count, result.error)
            except SqlValidationError as e:
                logger.warning("External DB: retry validation blocked: %s", e)

    if result.error:
        logger.warning("External DB: query failed — falling through to knowledge base: %s", result.error[:200])
        return False

    # If the DB returned 0 rows, fall through to knowledge base
    if result.row_count == 0:
        logger.info("External DB: 0 rows returned — falling through to knowledge base")
        return False

    # Synthesize answer
    db_results_text = result.format_for_llm()
    logger.info("External DB: synthesizing answer from %d rows", result.row_count)
    answer = _run_async(
        answer_db_question(
            question=cleaned_question,
            db_name=config.display_name,
            db_results_text=db_results_text,
            user_id=user_id,
            channel_id=channel_id,
        )
    )
    _say_blocks(say, db_result_blocks(answer, config.display_name, result.row_count), thread_ts, answer)
    return True


def _try_devops_question(text, user_id, channel_id, say, thread_ts) -> bool:
    """Try to answer from Azure DevOps. Returns True if handled."""
    from src.devops import get_config
    from src.devops.queries import matches_devops

    config = get_config()
    if not config:
        return False

    if not matches_devops(text):
        return False

    logger.info("DevOps: keyword match, querying Azure DevOps")
    say(text=":rocket: Checking Azure DevOps...", thread_ts=thread_ts)

    try:
        from src.devops.handler import handle_devops_question

        answer = _run_async(handle_devops_question(text, user_id, channel_id))
        if answer:
            _say_blocks(say, answer_blocks(answer), thread_ts, answer)
            return True
        # No results — fall through to knowledge base
        logger.info("DevOps: no results, falling through")
        return False
    except Exception:
        logger.exception("DevOps query failed")
        return False


def _handle_create_devops(text, user_id, say, thread_ts):
    """Create a work item in Azure DevOps."""
    from src.devops import get_config
    from src.devops.client import DevOpsClient

    config = get_config()
    if not config:
        say(text="Azure DevOps is not configured.", thread_ts=thread_ts)
        return

    match = CREATE_DEVOPS_RE.match(text)
    if not match:
        say(
            text=(
                "Usage: `create task: Title of the task`\n"
                "Target a specific project: `create task in ProjectName: Title`\n"
                "Supported types: `task`, `bug`, `issue`, `user story`, `feature`\n"
                "You can add details on the next line:\n"
                "```create bug: Login page crashes\n"
                "Steps to reproduce: open Safari, click login...```"
            ),
            thread_ts=thread_ts,
        )
        return

    raw_type = match.group(1).strip().lower()
    explicit_project = match.group(2)  # Optional "in <project>"
    body = match.group(3).strip()

    # Map friendly names to Azure DevOps work item types
    type_map = {
        "task": "Task",
        "bug": "Bug",
        "issue": "Issue",
        "user story": "User Story",
        "userstory": "User Story",
        "feature": "Feature",
    }
    wi_type = type_map.get(raw_type, "Task")

    # Split title from description (first line = title, rest = description)
    lines = body.split("\n", 1)
    title = lines[0].strip()
    description = lines[1].strip() if len(lines) > 1 else ""

    if not title:
        say(text="Please provide a title after the colon.", thread_ts=thread_ts)
        return

    # Resolve project: explicit "in <project>" > first configured project
    # Supports both real DevOps names and friendly aliases (e.g. "Oxiom" → "globalConnectivity")
    project = config.projects[0]
    if explicit_project:
        resolved = config.resolve_project(explicit_project)
        if resolved:
            project = resolved
        else:
            all_names = list(config.project_aliases.keys()) + config.projects
            names = ", ".join(f"`{n}`" for n in all_names)
            say(
                text=f":warning: Unknown project `{explicit_project}`. Available: {names}",
                thread_ts=thread_ts,
            )
            return
    display = config.display_name(project)
    label = f"{display} ({project})" if display != project else project
    say(text=f":rocket: Creating {wi_type} in {label}...", thread_ts=thread_ts)

    try:
        client = DevOpsClient(config)
        _run_async(client.authenticate())
        result = _run_async(client.create_work_item(
            project=project,
            work_item_type=wi_type,
            title=title,
            description=description,
        ))
        _run_async(client.close())

        wi_id = result.get("id", "?")
        wi_url = result.get("_links", {}).get("html", {}).get("href", "")

        if not wi_url:
            # Build URL manually as fallback
            org = config.organization
            wi_url = f"https://dev.azure.com/{org}/{project}/_workitems/edit/{wi_id}"

        response = (
            f":white_check_mark: *{wi_type} #{wi_id}* created in {label}\n"
            f"*Title:* {title}\n"
        )
        if description:
            desc_preview = description[:200] + ("..." if len(description) > 200 else "")
            response += f"*Description:* {desc_preview}\n"
        response += f"\n<{wi_url}|:link: Open in Azure DevOps> to assign, set priority, and add details."

        say(text=response, thread_ts=thread_ts)
        logger.info("DevOps: created %s #%s in %s", wi_type, wi_id, project)

    except Exception:
        logger.exception("Failed to create DevOps work item")
        say(
            text=":warning: Failed to create work item. Check bot logs and ensure the PAT has *Work Items: Read & Write* permission.",
            thread_ts=thread_ts,
        )


GOAL_TRACK_RE = re.compile(
    r"(?:goals?|epics?|sprint|iteration)\s*(?:progress|status|tracking|report|check|goals?)"
    r"(?:\s+(.+))?",
    re.IGNORECASE,
)


def _handle_goal_track(text, say, thread_ts):
    """Show Epic/goal progress from Azure DevOps."""
    from src.config import settings
    from src.knowledge.goals import generate_goal_report
    from src.llm.client import achat
    from src.llm.prompts import GOAL_SUMMARY_PROMPT, GOAL_SUMMARY_SYSTEM

    # Parse optional project name
    project_filter = None
    match = GOAL_TRACK_RE.search(text)
    if match and match.group(1):
        project_filter = match.group(1).strip()
    # Also handle "how are we tracking on goals Oxiom" style
    if not project_filter:
        track_match = re.search(
            r"tracking\s+on\s+(?:goals?|epics?)\s+(.+)", text, re.IGNORECASE
        )
        if track_match:
            project_filter = track_match.group(1).strip()

    label = f" for {project_filter}" if project_filter else ""
    say(text=f":chart_with_upwards_trend: Checking goal progress{label}...", thread_ts=thread_ts)

    try:
        epics = _run_async(generate_goal_report(project_filter))

        if not epics:
            say(
                text="No active sprint goals found. Make sure Epics have children in the current sprint.",
                thread_ts=thread_ts,
            )
            return

        # Generate optional LLM summary
        summary = None
        try:
            progress_lines = []
            for ep in epics:
                pct = round(100 * ep.done_items / ep.total_items) if ep.total_items else 0
                progress_lines.append(
                    f"- {ep.title}: {ep.done_items}/{ep.total_items} ({pct}%), "
                    f"{ep.in_progress_items} in progress, {ep.new_items} new"
                )
            summary = _run_async(achat(
                GOAL_SUMMARY_PROMPT.format(progress_data="\n".join(progress_lines)),
                system=GOAL_SUMMARY_SYSTEM,
                model=settings.synthesis_model,
                max_tokens=300,
                operation="goal_summary",
            ))
        except Exception:
            logger.debug("Could not generate goal summary", exc_info=True)

        blocks = goal_progress_blocks(epics, summary)
        _say_blocks(say, blocks, thread_ts, "Goal Progress")

    except Exception:
        logger.exception("Failed to fetch goal progress")
        _say_blocks(
            say, error_block("Failed to fetch goal progress from Azure DevOps."),
            thread_ts, "Error",
        )


def _handle_pr_status(text, say, thread_ts):
    """Show open PRs across projects — manual trigger for PR nudge."""
    from src.devops import get_config
    from src.devops.client import DevOpsClient
    from src.slack.formatters import pr_nudge_blocks

    config = get_config()
    if not config:
        say(text="Azure DevOps is not configured.", thread_ts=thread_ts)
        return

    say(text=":mag: Checking open pull requests...", thread_ts=thread_ts)

    # Parse optional project filter from text
    # Strip leading verbs + PR keywords to isolate the project name
    project_filter = re.sub(
        r"^(?:show|list|get|check)?\s*(?:open|pending|active|all)?\s*"
        r"(?:pull\s+requests?|prs?)\s*(?:status|nudge|review|to\s+review|for\s+review)?\s*",
        "", text, flags=re.IGNORECASE,
    ).strip()
    # Strip filler words: "in the apto project" → "apto"
    project_filter = re.sub(
        r"^(in|for)\s+(the\s+)?", "", project_filter, flags=re.IGNORECASE,
    ).strip()
    project_filter = re.sub(
        r"\s+(project|repo|repository)$", "", project_filter, flags=re.IGNORECASE,
    ).strip() or None

    try:
        client = DevOpsClient(config)
        _run_async(client.authenticate())

        if project_filter:
            resolved = config.resolve_project(project_filter)
            projects = {project_filter: resolved} if resolved else {}
        else:
            # Use all configured projects
            projects = {
                config.display_name(p): p for p in config.projects
            }

        if not projects:
            say(text=f"Unknown project '{project_filter}'.", thread_ts=thread_ts)
            return

        all_blocks: list[dict] = []
        for display_name, real_name in projects.items():
            try:
                prs = _run_async(client.get_pull_requests(real_name, status="active"))
                # Exclude drafts
                prs = [pr for pr in prs if not pr.get("isDraft", False)]
                logger.info("PR status for %s: %d active PRs (excl. drafts)", real_name, len(prs))
                if prs:
                    all_blocks.extend(pr_nudge_blocks(prs, display_name))
            except Exception:
                logger.warning("Could not fetch PRs for %s", real_name, exc_info=True)

        _run_async(client.close())

        if all_blocks:
            _say_blocks(say, all_blocks, thread_ts, "Open PRs")
        else:
            say(text="No open pull requests found.", thread_ts=thread_ts)
    except Exception:
        logger.exception("Failed to fetch PR status")
        _say_blocks(
            say, error_block("Failed to fetch PRs from Azure DevOps."),
            thread_ts, "Error",
        )


def _handle_meeting_prep(text, user_id, channel_id, say, thread_ts):
    """Generate a meeting prep briefing from all available data sources."""
    from src.knowledge.meeting_prep import prepare_meeting_briefing

    m = MEETING_PREP_RE.search(text)
    topic = m.group(1).strip() if m else text.strip()
    if not topic:
        say(text="Please specify a topic, e.g. `prep meeting with Acme`", thread_ts=thread_ts)
        return

    say(text=f":briefcase: Preparing meeting briefing for *{topic}*...", thread_ts=thread_ts)
    answer = _run_async(prepare_meeting_briefing(topic, user_id, channel_id))
    _say_blocks(say, answer_blocks(answer), thread_ts, answer)


def _handle_list(text, user_id, channel_id, say, thread_ts):
    if "my" in text.lower():
        learnings = list_learnings_sync(author_id=user_id, limit=10)
        title = "Your Learnings"
    else:
        learnings = list_learnings_sync(limit=20)
        title = "Recent Learnings"
    _say_blocks(say, learning_list_blocks(learnings, title), thread_ts, title)


def _handle_search(text, user_id, channel_id, say, thread_ts):
    match = SEARCH_RE.search(text)
    if not match:
        say(text='Usage: `list learnings about "topic"`', thread_ts=thread_ts)
        return
    search_term = match.group(1)
    learnings = list_learnings_sync(search_text=search_term, limit=10)
    _say_blocks(say, learning_list_blocks(learnings, f'Learnings about "{search_term}"'), thread_ts, f'Learnings about "{search_term}"')


def _handle_update(text, user_id, say, thread_ts):
    match = UPDATE_RE.search(text)
    if not match:
        say(text='Usage: `update learning <id> "new text"`', thread_ts=thread_ts)
        return
    id_input = match.group(1)
    learning_id = _run_async(resolve_learning_id(id_input))
    if not learning_id:
        _say_blocks(say, error_block("Learning not found. Check the ID and try again."), thread_ts, "Not found")
        return
    new_text = match.group(2)
    result = update_learning_sync(learning_id=learning_id, new_text=new_text, author_id=user_id)
    if result is None:
        _say_blocks(say, error_block("Learning not found or you don't have permission to update it."), thread_ts, "Not found or unauthorized")
    else:
        say(text=f":white_check_mark: Learning updated. New ID: `{str(result.id)[:8]}`", thread_ts=thread_ts)


def _handle_delete(text, user_id, say, thread_ts):
    match = DELETE_RE.search(text)
    if not match:
        say(text="Usage: `delete learning <id>`", thread_ts=thread_ts)
        return
    id_input = match.group(1)
    learning_id = _run_async(resolve_learning_id(id_input))
    if not learning_id:
        _say_blocks(say, error_block("Learning not found. Check the ID and try again."), thread_ts, "Not found")
        return
    success = soft_delete_learning_sync(learning_id, user_id)
    if success:
        say(text=":white_check_mark: Learning deleted.", thread_ts=thread_ts)
    else:
        _say_blocks(say, error_block("Learning not found or you don't have permission to delete it."), thread_ts, "Not found or unauthorized")


def _handle_catchup(text, user_id, channel_id, say, thread_ts):
    match = CATCHUP_RE.search(text)
    if not match:
        say(text='Usage: `catch me up on "topic"`', thread_ts=thread_ts)
        return
    topic = match.group(1)
    say(text=f":books: Preparing briefing on *{topic}*...", thread_ts=thread_ts)
    answer = _run_async(catchup(topic, user_id, channel_id))
    _say_blocks(say, answer_blocks(answer), thread_ts, answer)


def _handle_learn_thread(event, user_id, channel_id, scope, say, client, thread_ts):
    # thread_ts from the event tells us which thread we're in
    actual_thread_ts = event.get("thread_ts")
    if not actual_thread_ts:
        say(text="Use this command inside a thread to learn its contents.", thread_ts=thread_ts)
        return

    say(text=":hourglass_flowing_sand: Reading thread and processing...", thread_ts=thread_ts)

    # Fetch all messages in the thread (paginate if needed)
    all_messages = []
    cursor = None
    while True:
        kwargs = {"channel": channel_id, "ts": actual_thread_ts, "limit": 200}
        if cursor:
            kwargs["cursor"] = cursor
        try:
            result = client.conversations_replies(**kwargs)
        except Exception:
            logger.exception("Failed to fetch thread replies for %s in %s", actual_thread_ts, channel_id)
            say(text="Could not read thread messages. Make sure I have access to this channel.", thread_ts=thread_ts)
            return
        all_messages.extend(result.get("messages", []))
        cursor = result.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break

    logger.info("Thread %s: fetched %d messages", actual_thread_ts, len(all_messages))

    # Collect human messages — preserve original text (don't strip mentions)
    command_ts = event.get("ts")
    lines = []
    for msg in all_messages:
        if msg.get("bot_id") or msg.get("subtype"):
            continue
        # Skip the "learn this thread" command itself
        if msg.get("ts") == command_ts:
            continue
        msg_text = (msg.get("text") or "").strip()
        if not msg_text:
            continue
        user = msg.get("user", "unknown")
        lines.append(f"<@{user}>: {msg_text}")

    if not lines:
        say(text="No messages found in this thread to learn.", thread_ts=thread_ts)
        return

    logger.info("Thread learning: %d messages", len(lines))

    author_name = _resolve_user_name(client, user_id)
    source_url = _get_permalink(client, channel_id, actual_thread_ts)

    # Ingest each message as a separate Graphiti episode for better entity extraction
    learning = _run_async(
        ingest_messages(
            messages=lines,
            author_id=user_id,
            author_name=author_name,
            channel_id=channel_id,
            source_msg_ts=actual_thread_ts,
            source_url=source_url,
            scope=scope,
        )
    )
    count = len(lines)
    summary = f"Thread with {count} message{'s' if count != 1 else ''}"
    _say_blocks(say, learning_confirmation(learning, summary), thread_ts, f"Learned: {summary}")

    # Generate follow-up questions (only for substantial threads)
    if len(lines) >= 3:
        try:
            from src.knowledge.followup import generate_follow_up_questions

            combined_text = "\n".join(lines)
            questions = _run_async(generate_follow_up_questions(combined_text))
            if questions:
                follow_up = ":thinking_face: *Want to add more context?*\n"
                for i, q in enumerate(questions, 1):
                    follow_up += f"{i}. {q}\n"
                follow_up += "\n_Just reply in this thread and I'll save it._"
                say(text=follow_up, thread_ts=thread_ts)
        except Exception:
            logger.debug("Follow-up question generation failed", exc_info=True)


def _handle_learn_url(text, user_id, channel_id, scope, say, client, thread_ts):
    """Fetch content from one or more URLs and ingest as learnings."""
    # Extract all URLs — handle Slack's <url> wrapping and comma/space separation
    urls = re.findall(r"<?(?P<url>https?://[^\s>,|]+)>?", text)
    # Deduplicate while preserving order (Slack often doubles URLs in <url|display>)
    urls = list(dict.fromkeys(urls))
    if not urls:
        say(text="I couldn't find a URL in your message.", thread_ts=thread_ts)
        return

    if len(urls) == 1:
        _learn_single_url(urls[0], user_id, channel_id, scope, say, thread_ts)
    else:
        say(text=f":hourglass_flowing_sand: Fetching content from {len(urls)} URLs...", thread_ts=thread_ts)
        successes = []
        failures = []
        for url in urls:
            result = _learn_single_url(url, user_id, channel_id, scope, say=None, thread_ts=None)
            if result:
                successes.append(result)
            else:
                failures.append(url)

        lines = []
        for title, learning_id in successes:
            lines.append(f":white_check_mark: {title} (ID: `{str(learning_id)[:8]}`)")
        for url in failures:
            lines.append(f":x: {url}")
        summary = f"Learned from {len(successes)}/{len(urls)} URLs"
        if failures:
            summary += f" ({len(failures)} failed)"
        say(text=f"*{summary}*\n" + "\n".join(lines), thread_ts=thread_ts)


def _learn_single_url(url, user_id, channel_id, scope, say, thread_ts):
    """Fetch and ingest a single URL. Returns (title, learning_id) on success, None on failure.

    When *say* is provided, posts progress/error messages directly (single-URL mode).
    """
    from src.knowledge.url_learning import fetch_url_content

    if say:
        say(text=f":hourglass_flowing_sand: Fetching content from {url}...", thread_ts=thread_ts)

    try:
        content, source_type, title = _run_async(fetch_url_content(url))
        logger.info("URL fetch OK: type=%s, title=%s, len=%d", source_type, title, len(content))
    except Exception as e:
        logger.exception("Failed to fetch URL: %s", url)
        if say:
            _say_blocks(
                say, error_block(f"Could not fetch content from that URL: {e}"),
                thread_ts, "Error",
            )
        return None

    try:
        logger.info("Ingesting URL content: %s (%d chars)", url[:120], len(content))
        learning = _run_async(
            ingest_learning(
                text=content,
                author_id=user_id,
                author_name=title,
                channel_id=channel_id,
                source_url=url,
                scope=scope,
                source_type=source_type,
            )
        )
        logger.info("URL ingestion OK: learning_id=%s", learning.id)
    except Exception as e:
        logger.exception("Failed to ingest URL content: %s", url)
        if say:
            _say_blocks(
                say, error_block(f"Failed to process the content from that URL: {e}"),
                thread_ts, "Error",
            )
        return None

    if say:
        summary = f"Learned from URL: {title}"
        _say_blocks(say, learning_confirmation(learning, summary), thread_ts, summary)

        # Ask follow-up questions to encourage adding context
        try:
            from src.knowledge.followup import generate_follow_up_questions

            questions = _run_async(generate_follow_up_questions(content[:6000]))
            if questions:
                follow_up = ":thinking_face: *Want to add more context about this?*\n"
                follow_up += "\n".join(f"• {q}" for q in questions)
                say(text=follow_up, thread_ts=thread_ts)
        except Exception:
            logger.debug("Follow-up question generation failed for URL", exc_info=True)

    return (title, learning.id)


def _fetch_thread_messages(event, channel_id, client):
    """Fetch all human messages from a thread. Returns list of formatted lines."""
    actual_thread_ts = event.get("thread_ts")
    if not actual_thread_ts:
        return None, None

    all_messages = []
    cursor = None
    while True:
        kwargs = {"channel": channel_id, "ts": actual_thread_ts, "limit": 200}
        if cursor:
            kwargs["cursor"] = cursor
        result = client.conversations_replies(**kwargs)
        all_messages.extend(result.get("messages", []))
        cursor = result.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break

    command_ts = event.get("ts")
    lines = []
    for msg in all_messages:
        if msg.get("bot_id") or msg.get("subtype"):
            continue
        if msg.get("ts") == command_ts:
            continue
        msg_text = (msg.get("text") or "").strip()
        if not msg_text:
            continue
        user = msg.get("user", "unknown")
        lines.append(f"<@{user}>: {msg_text}")

    return lines, actual_thread_ts


def _handle_action_points(event, user_id, channel_id, scope, say, client, thread_ts):
    """Extract action points from a thread or the message text."""
    raw_text = _clean_message(event.get("text", ""))

    # Remove the command prefix to get any inline text
    inline_text = re.sub(
        r"^(action\s*(?:points|items)|extract\s+actions?|meeting\s+actions?)\s*",
        "", raw_text, flags=re.IGNORECASE,
    ).strip()

    # Check if we're in a thread
    actual_thread_ts = event.get("thread_ts")
    text_to_analyze = ""

    if actual_thread_ts:
        say(text=":clipboard: Reading thread and extracting action points...", thread_ts=thread_ts)
        try:
            lines, _ = _fetch_thread_messages(event, channel_id, client)
        except Exception:
            logger.exception("Failed to fetch thread for action points")
            say(text="Could not read thread messages.", thread_ts=thread_ts)
            return
        if not lines:
            say(text="No messages found in this thread.", thread_ts=thread_ts)
            return
        text_to_analyze = "\n".join(lines)
    elif inline_text:
        say(text=":clipboard: Extracting action points...", thread_ts=thread_ts)
        text_to_analyze = inline_text
    else:
        say(
            text="Use this command in a thread, or provide meeting notes after the command.\n"
                 'Example: `action points <paste meeting notes here>`',
            thread_ts=thread_ts,
        )
        return

    items = _run_async(extract_action_points(text_to_analyze))

    if not items:
        say(text="No clear action items found in the text.", thread_ts=thread_ts)
        return

    # Also ingest the content as a learning
    author_name = _resolve_user_name(client, user_id)
    source_url = _get_permalink(client, channel_id, actual_thread_ts or event.get("ts", ""))
    learning = _run_async(
        ingest_learning(
            text=text_to_analyze,
            author_id=user_id,
            author_name=author_name,
            channel_id=channel_id,
            source_msg_ts=actual_thread_ts or event.get("ts"),
            source_url=source_url,
            scope=scope,
        )
    )

    _say_blocks(
        say,
        action_points_blocks(items, str(learning.id)),
        thread_ts,
        f"Action Points ({len(items)} items)",
    )


def _handle_digest(text, channel_id, say, thread_ts):
    """Manually trigger the weekly digest. Optionally filter by project: 'digest Oxiom'."""
    from src.config import settings
    from src.scheduler.jobs import _fetch_weekly_prs
    from src.slack.formatters import digest_blocks
    from src.db.database import async_session
    from src.db.models import Learning
    from src.llm.prompts import DIGEST_PROMPT, DIGEST_SYSTEM
    from sqlalchemy import or_
    from src.llm.client import achat
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import select

    # Parse optional project name: "digest Oxiom" or "weekly briefing Oxiom"
    project_filter = None
    cleaned = re.sub(r"^(digest|weekly\s+(briefing|digest|summary|report)|briefing)\s*", "", text.strip(), flags=re.IGNORECASE).strip()
    if cleaned:
        project_filter = cleaned

    label = f" for {project_filter}" if project_filter else ""
    say(text=f":hourglass_flowing_sand: Generating weekly briefing{label}...", thread_ts=thread_ts)

    try:
        one_week_ago = datetime.now(timezone.utc) - timedelta(days=7)

        async def _generate():
            # Build project search terms for filtering learnings
            project_search_terms: list[str] = []
            if project_filter:
                from src.devops import get_config as get_devops_config
                devops_config = get_devops_config()
                if devops_config:
                    resolved = devops_config.resolve_project(project_filter)
                    if resolved:
                        project_search_terms.append(resolved)
                        if " " in resolved:
                            project_search_terms.append(resolved.replace(" ", "%20"))
                        for alias, devops_name in devops_config.project_aliases.items():
                            if devops_name.lower() == resolved.lower() and len(alias) >= 4:
                                project_search_terms.append(alias)

            async with async_session() as session:
                query = (
                    select(Learning)
                    .where(Learning.is_deleted == False, Learning.created_at >= one_week_ago)
                    .order_by(Learning.created_at.desc())
                )
                if project_search_terms:
                    conditions = []
                    for term in project_search_terms:
                        pattern = f"%{term}%"
                        conditions.append(Learning.original_text.ilike(pattern))
                        conditions.append(Learning.author_name.ilike(pattern))
                        conditions.append(Learning.source_url.ilike(pattern))
                    query = query.where(or_(*conditions))
                result = await session.execute(query)
                learnings = list(result.scalars().all())

            pr_summary = await _fetch_weekly_prs(project_filter)
            has_prs = not pr_summary.startswith("No ") and not pr_summary.startswith("Could not") and not pr_summary.startswith("Unknown")

            if not learnings and not has_prs:
                return None, 0, 0

            entity_names = []
            try:
                from src.graph.queries import get_recent_entities
                entities = await get_recent_entities(days=7)
                entity_names = [e["name"] for e in entities]
            except Exception:
                logger.debug("Could not fetch recent entities for digest")

            learnings_text = "\n".join(
                f"- [{lr.author_name or lr.author_id}]: {lr.original_text[:200]}" for lr in learnings
            ) if learnings else "No new learnings this week."

            # Fetch goal progress
            goals_text = "No active sprint goals."
            try:
                from src.knowledge.goals import generate_goal_report
                epics = await generate_goal_report(project_filter)
                if epics:
                    goal_lines = []
                    for ep in epics:
                        pct = round(100 * ep.done_items / ep.total_items) if ep.total_items else 0
                        goal_lines.append(f"- {ep.title}: {ep.done_items}/{ep.total_items} ({pct}%)")
                    goals_text = "\n".join(goal_lines)
            except Exception:
                logger.debug("Could not fetch goal progress for manual digest")

            # Cap input size to avoid huge prompts
            if len(pr_summary) > 15000:
                pr_summary = pr_summary[:15000] + "\n... (truncated)"
            if len(learnings_text) > 10000:
                learnings_text = learnings_text[:10000] + "\n... (truncated)"

            text = await achat(
                DIGEST_PROMPT.format(
                    pr_summary=pr_summary,
                    count=len(learnings),
                    learnings=learnings_text,
                    entities=", ".join(entity_names) if entity_names else "none",
                    goals=goals_text,
                ),
                system=DIGEST_SYSTEM,
                model=settings.synthesis_model,
                max_tokens=8192,
                operation="digest",
            )
            pr_count = pr_summary.count("  - ") if has_prs else 0
            return text, len(learnings), pr_count

        digest_text, learning_count, pr_count = _run_async(_generate())

        if digest_text is None:
            say(text="Nothing to report — no learnings or merged PRs this week.", thread_ts=thread_ts)
            return

        blocks = digest_blocks(digest_text, learning_count, pr_count)
        _say_blocks(say, blocks, thread_ts, "Weekly Progress Briefing")

    except Exception:
        logger.exception("Failed to generate manual digest")
        say(text=":warning: Failed to generate the weekly briefing.", thread_ts=thread_ts)


def _handle_stats(user_id, say, thread_ts):
    from datetime import datetime, timedelta, timezone
    total = _run_async(count_learnings())
    mine = _run_async(count_learnings(author_id=user_id))
    week_ago = datetime.now(timezone.utc) - timedelta(days=7)
    recent = _run_async(count_learnings(since=week_ago))
    say(
        text=(
            f":bar_chart: *Knowledge Base Stats*\n"
            f"Total learnings: *{total}*\n"
            f"Added this week: *{recent}*\n"
            f"Your learnings: *{mine}*"
        ),
        thread_ts=thread_ts,
    )


def _handle_sources(say, thread_ts):
    from sqlalchemy import func, select
    from src.db.database import async_session
    from src.db.models import ConnectorDocument

    async def _fetch():
        async with async_session() as session:
            # Count by connector
            count_q = (
                select(
                    ConnectorDocument.connector_name,
                    func.count(ConnectorDocument.id).label("cnt"),
                )
                .group_by(ConnectorDocument.connector_name)
            )
            counts = (await session.execute(count_q)).all()

            # Recent 15 documents
            recent_q = (
                select(ConnectorDocument)
                .order_by(ConnectorDocument.last_synced.desc())
                .limit(15)
            )
            recent = (await session.execute(recent_q)).scalars().all()
            return counts, recent

    counts, recent = _run_async(_fetch())

    if not counts and not recent:
        say(text="No synced documents found yet.", thread_ts=thread_ts)
        return

    lines = [":file_folder: *Synced Document Sources*\n"]
    if counts:
        for connector_name, cnt in counts:
            lines.append(f"• *{connector_name}*: {cnt} documents")
        lines.append("")

    if recent:
        lines.append("*Recently synced:*")
        for doc in recent:
            title = doc.title or doc.external_id
            if len(title) > 80:
                title = title[:77] + "..."
            date = doc.last_synced.strftime("%Y-%m-%d %H:%M") if doc.last_synced else "—"
            url_part = f" (<{doc.external_url}|link>)" if doc.external_url else ""
            lines.append(f"• `{date}` {title}{url_part} _({doc.connector_name})_")

    say(text="\n".join(lines), thread_ts=thread_ts)


def _handle_export(user_id, say, thread_ts):
    learnings = list_learnings_sync(limit=1000)
    data = [
        {
            "id": str(lr.id),
            "text": lr.original_text,
            "author": lr.author_name or lr.author_id,
            "scope": lr.scope,
            "created_at": lr.created_at.isoformat(),
        }
        for lr in learnings
    ]
    export_json = json.dumps(data, indent=2)
    if len(export_json) > 3000:
        say(
            text=f"Export contains {len(data)} learnings. Here are the first entries:\n```{export_json[:2500]}...```",
            thread_ts=thread_ts,
        )
    else:
        say(text=f"```{export_json}```", thread_ts=thread_ts)


def _handle_listen(channel_id, say, thread_ts):
    _run_async(set_listening(channel_id, True))
    say(
        text=":ear: Now passively listening to this channel. All messages will be saved as learnings.\nUse `stop listening` to disable.",
        thread_ts=thread_ts,
    )


def _handle_stop_listen(channel_id, say, thread_ts):
    _run_async(set_listening(channel_id, False))
    say(
        text=":mute: Stopped listening to this channel. Messages will no longer be passively ingested.",
        thread_ts=thread_ts,
    )


# Passive listening: minimum message length to trigger follow-up questions
_PASSIVE_FOLLOWUP_MIN_LENGTH = 300


def _handle_passive_listen(event: dict, client=None):
    """Silently ingest channel messages when passive listening is enabled."""
    # Skip bot messages and subtypes (edits, joins, etc.)
    # Allow file_share through — users share images/files with text we want to capture.
    subtype = event.get("subtype")
    if event.get("bot_id") or (subtype and subtype != "file_share"):
        return

    channel_id = event.get("channel", "")
    if not channel_id:
        return

    # Check if listening is enabled for this channel
    listening = _run_async(is_listening(channel_id))
    if not listening:
        return

    text = event.get("text", "").strip()
    user_id = event.get("user", "")
    msg_ts = event.get("ts")

    # For file_share messages with no text, build a description from attached files
    if not text and event.get("files"):
        file_descs = []
        for f in event["files"]:
            name = f.get("name") or f.get("title") or "file"
            comment = f.get("initial_comment", {}).get("comment", "")
            file_descs.append(f"[Shared file: {name}]" + (f" {comment}" if comment else ""))
        text = " ".join(file_descs)

    if not text or not user_id:
        return

    # Don't ingest messages that look like bot commands (starts with mention)
    if BOT_MENTION_RE.match(text):
        return

    logger.info("Passive listen ingesting from %s in %s: %s", user_id, channel_id, text[:80])
    try:
        _run_async(
            ingest_learning(
                text=text,
                author_id=user_id,
                channel_id=channel_id,
                source_msg_ts=msg_ts,
                scope="channel",
            )
        )
    except Exception:
        logger.exception("Failed to passively ingest message in channel %s", channel_id)
        return

    # For substantial messages (meeting notes, knowledge dumps), ask follow-up questions
    if client and len(text) >= _PASSIVE_FOLLOWUP_MIN_LENGTH:
        try:
            from src.knowledge.followup import generate_follow_up_questions

            questions = _run_async(generate_follow_up_questions(text))
            if questions:
                follow_up = ":wave: I saved this to the knowledge base. A few things that could help clarify:\n"
                for i, q in enumerate(questions, 1):
                    follow_up += f"{i}. {q}\n"
                follow_up += "\n_Reply in this thread and I'll save it too._"
                client.chat_postMessage(
                    channel=channel_id,
                    text=follow_up,
                    thread_ts=msg_ts,
                )
        except Exception:
            logger.debug("Passive follow-up question generation failed", exc_info=True)


def _handle_thread_save_reaction(event: dict, item: dict, client):
    """Auto-save a thread when someone reacts with :white_check_mark: to a watcher suggestion."""
    from src.knowledge.thread_watcher import SUGGESTION_MARKER

    channel_id = item.get("channel", "")
    msg_ts = item.get("ts", "")
    user_id = event.get("user", "")

    if not channel_id or not msg_ts:
        return

    # Fetch the message that was reacted to
    try:
        result = client.conversations_history(
            channel=channel_id, latest=msg_ts, inclusive=True, limit=1,
        )
        messages = result.get("messages", [])
        if not messages:
            return
        msg = messages[0]
    except Exception:
        return

    # Only act on bot's own suggestion messages
    if SUGGESTION_MARKER not in msg.get("text", ""):
        return

    thread_ts = msg.get("thread_ts")
    if not thread_ts:
        return

    logger.info("Thread watcher: :white_check_mark: reaction on suggestion in %s/%s", channel_id, thread_ts)

    # Fetch and ingest the thread (reuse learn-thread logic)
    try:
        all_messages = []
        cursor = None
        while True:
            kwargs = {"channel": channel_id, "ts": thread_ts, "limit": 200}
            if cursor:
                kwargs["cursor"] = cursor
            result = client.conversations_replies(**kwargs)
            all_messages.extend(result.get("messages", []))
            cursor = result.get("response_metadata", {}).get("next_cursor")
            if not cursor:
                break

        # Collect human messages (skip bot messages)
        lines = []
        for m in all_messages:
            if m.get("bot_id") or m.get("subtype"):
                continue
            text = m.get("text", "").strip()
            if text:
                msg_user = m.get("user", "unknown")
                lines.append(f"<@{msg_user}>: {text}")

        if not lines:
            return

        # Get permalink for source_url
        source_url = _get_permalink(client, channel_id, thread_ts)

        # Ingest
        from src.knowledge.ingestion import ingest_messages
        learning = _run_async(
            ingest_messages(
                messages=lines,
                author_id=user_id,
                channel_id=channel_id,
                source_msg_ts=thread_ts,
                source_url=source_url,
                scope="global",
            )
        )

        # Confirm in thread
        client.chat_postMessage(
            channel=channel_id,
            thread_ts=thread_ts,
            text=f":white_check_mark: Saved! This thread ({len(lines)} messages) is now in the knowledge base.",
        )
        logger.info(
            "Thread watcher: saved thread %s/%s as learning %s (%d messages)",
            channel_id, thread_ts, learning.id, len(lines),
        )
    except Exception:
        logger.exception("Thread watcher: failed to save thread %s/%s", channel_id, thread_ts)


def _log_feedback(item: dict, value: int):
    logger.info("Feedback %+d on message %s in %s", value, item.get("ts"), item.get("channel"))
    # Could update QueryLog feedback here if we track message ts -> query mapping
