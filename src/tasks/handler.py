"""Slack command handler for scheduled tasks."""

import logging
import re
from datetime import datetime, timezone

from src.async_loop import run_async
from src.tasks.config import (
    TaskConfig,
    delete_task,
    generate_task_name,
    load_all_tasks,
    load_task,
    save_task,
)
from src.tasks.parser import parse_schedule

logger = logging.getLogger(__name__)

# Schedule fragment: match schedule text, allowing HH:MM times (colon followed by digits)
# before hitting the delimiter colon.  e.g. "weekdays 08:00" or "daily at 14:30".
_SCHED = r"(?:every|daily|weekdays|cron)\s+[^:]+(?::\d{2})?"

# Parse: task add db [db_name] <schedule>: <instruction> [-> #channel]
_ADD_DB_RE = re.compile(
    rf"^tasks?\s+add\s+db\s+(?:(\w+)\s+)?({_SCHED}):\s*(.+)$",
    re.IGNORECASE | re.DOTALL,
)
# Parse: task add web <url> <schedule>: <instruction> [-> #channel]
# Handles Slack URL formats: plain URL, <URL>, and <URL|display_text>.
_ADD_WEB_RE = re.compile(
    rf"^tasks?\s+add\s+web\s+<?([^\s|>]+)(?:\|[^>]*)?>?\s+({_SCHED}):\s*(.+)$",
    re.IGNORECASE | re.DOTALL,
)
# Parse: task add kb <schedule>: <instruction> [-> #channel]
_ADD_KB_RE = re.compile(
    rf"^tasks?\s+add\s+kb\s+({_SCHED}):\s*(.+)$",
    re.IGNORECASE | re.DOTALL,
)
# Parse: task <action> <name>
_ACTION_RE = re.compile(
    r"^tasks?\s+(remove|delete|pause|resume|check|history)\s+(\S+)\s*$",
    re.IGNORECASE,
)
# Parse: task update <name> schedule <new_schedule>
_UPDATE_SCHEDULE_RE = re.compile(
    r"^tasks?\s+update\s+(\S+)\s+schedule\s+(.+)$",
    re.IGNORECASE,
)
# Parse: task update <name> channel #channel or <#C123|channel>
_UPDATE_CHANNEL_RE = re.compile(
    r"^tasks?\s+update\s+(\S+)\s+channel\s+(?:<#(\w+)\|[^>]*>|#?(\S+))\s*$",
    re.IGNORECASE,
)
# Parse: task update <name> instruction: <new_text>
_UPDATE_INSTRUCTION_RE = re.compile(
    r"^tasks?\s+update\s+(\S+)\s+instruction:\s*(.+)$",
    re.IGNORECASE | re.DOTALL,
)
# Parse optional "-> #channel" or "-> <#C123|name>" at the end
_CHANNEL_SUFFIX_RE = re.compile(
    r"\s*->\s*(?:<#(\w+)\|[^>]*>|#?(\S+))\s*$",
)


def _extract_channel(text: str, default_channel: str) -> tuple[str, str]:
    """Extract -> #channel suffix from text. Returns (cleaned_text, channel_id)."""
    m = _CHANNEL_SUFFIX_RE.search(text)
    if m:
        channel = m.group(1) or m.group(2)
        cleaned = _CHANNEL_SUFFIX_RE.sub("", text).strip()
        return cleaned, channel
    return text, default_channel


def handle_task(text: str, user_id: str, channel_id: str, say, thread_ts=None):
    """Dispatch task subcommands."""
    cleaned = text.strip()

    # List
    if re.match(r"^tasks?\s*$", cleaned, re.IGNORECASE) or re.match(
        r"^tasks?\s+(list|status)\s*$", cleaned, re.IGNORECASE
    ):
        _handle_list(say, thread_ts)
        return

    # Add DB task
    m = _ADD_DB_RE.match(cleaned)
    if m:
        db_name = m.group(1)  # Optional explicit DB name
        schedule_raw = m.group(2).strip()
        instruction = m.group(3).strip()
        _handle_add(
            "db", schedule_raw, instruction, user_id, channel_id, say, thread_ts,
            db_name=db_name,
        )
        return

    # Add web task
    m = _ADD_WEB_RE.match(cleaned)
    if m:
        url = m.group(1).replace("&amp;", "&")
        schedule_raw = m.group(2).strip()
        instruction = m.group(3).strip()
        _handle_add(
            "web", schedule_raw, instruction, user_id, channel_id, say, thread_ts,
            url=url,
        )
        return

    # Add KB task
    m = _ADD_KB_RE.match(cleaned)
    if m:
        schedule_raw = m.group(1).strip()
        instruction = m.group(2).strip()
        _handle_add(
            "kb", schedule_raw, instruction, user_id, channel_id, say, thread_ts,
        )
        return

    # Action commands (remove, pause, resume, check, history)
    m = _ACTION_RE.match(cleaned)
    if m:
        action = m.group(1).lower()
        name = m.group(2)
        if action in ("remove", "delete"):
            _handle_remove(name, say, thread_ts)
        elif action == "pause":
            _handle_pause(name, say, thread_ts)
        elif action == "resume":
            _handle_resume(name, say, thread_ts)
        elif action == "check":
            _handle_check(name, say, thread_ts)
        elif action == "history":
            _handle_history(name, say, thread_ts)
        return

    # Update schedule
    m = _UPDATE_SCHEDULE_RE.match(cleaned)
    if m:
        _handle_update_schedule(m.group(1), m.group(2).strip(), say, thread_ts)
        return

    # Update channel
    m = _UPDATE_CHANNEL_RE.match(cleaned)
    if m:
        name = m.group(1)
        channel = m.group(2) or m.group(3)
        _handle_update_channel(name, channel, say, thread_ts)
        return

    # Update instruction
    m = _UPDATE_INSTRUCTION_RE.match(cleaned)
    if m:
        _handle_update_instruction(m.group(1), m.group(2).strip(), say, thread_ts)
        return

    say(
        text=(
            "Usage:\n"
            "• `task add db [db_name] <schedule>: [--anomaly] <instruction> [-> #channel]`\n"
            "• `task add web <url> <schedule>: [--anomaly] <instruction> [-> #channel]`\n"
            "• `task add kb <schedule>: [--anomaly] <instruction> [-> #channel]`\n"
            "• `task list`\n"
            "• `task check <name>` — run immediately\n"
            "• `task pause/resume <name>`\n"
            "• `task remove <name>`\n"
            "• `task history <name>` — last 10 runs\n"
            "• `task update <name> schedule <new_schedule>`\n"
            "• `task update <name> channel #channel`\n"
            "• `task update <name> instruction: <new_text>`\n"
            "\n"
            "Schedules: `every 5m`, `every 6h`, `every Friday at 12:15`, `daily 09:00`, `weekdays 14:00`, `cron 0 */6 * * *`"
        ),
        thread_ts=thread_ts,
    )


def _save_and_schedule(config: TaskConfig) -> None:
    """Persist a task config and add it to the running scheduler."""
    run_async(save_task(config))
    try:
        from src.tasks.scheduler import add_task_to_scheduler
        from src.scheduler.jobs import get_scheduler
        scheduler = get_scheduler()
        if scheduler:
            add_task_to_scheduler(scheduler, config)
    except Exception:
        logger.debug("Could not add task to scheduler (may not be running)")


def _handle_add(
    task_type: str, schedule_raw: str, instruction: str,
    user_id: str, channel_id: str, say, thread_ts,
    db_name: str | None = None, url: str | None = None,
):
    """Add a new scheduled task."""
    # Parse schedule
    parsed = parse_schedule(schedule_raw)
    if not parsed:
        say(
            text=f"Could not parse schedule: `{schedule_raw}`\n"
                 "Try: `every 5m`, `every 6h`, `every Friday at 12:15`, `daily 09:00`, `weekdays 14:00`, `cron 0 */6 * * *`",
            thread_ts=thread_ts,
        )
        return

    # Extract -> #channel
    instruction, target_channel = _extract_channel(instruction, channel_id)

    # Generate name and check collision
    name = generate_task_name(task_type, instruction)
    existing = run_async(load_task(name))
    if existing:
        say(
            text=f"A task named `{name}` already exists. Remove it first or use a different instruction.",
            thread_ts=thread_ts,
        )
        return

    # Check for --anomaly flag
    anomaly = "--anomaly" in instruction
    if anomaly:
        instruction = instruction.replace("--anomaly", "").strip()

    config = TaskConfig(
        name=name,
        task_type=task_type,
        instruction=instruction,
        schedule_raw=schedule_raw,
        schedule_type=parsed.schedule_type,
        schedule_params=parsed.schedule_params,
        target_channel=target_channel,
        url=url,
        db_name=db_name,
        anomaly=anomaly,
        created_by=user_id,
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    _save_and_schedule(config)

    anomaly_badge = " [anomaly]" if anomaly else ""
    lines = [
        f":clock1: Task added: `{name}`{anomaly_badge}",
        f"Type: {task_type} | Schedule: {parsed.description}",
        f"Instruction: _{instruction}_",
    ]
    if db_name:
        lines.append(f"Database: {db_name}")
    if url:
        lines.append(f"URL: {url}")
    lines.append(f"Channel: <#{target_channel}>")
    lines.append("First run will start shortly.")
    say(text="\n".join(lines), thread_ts=thread_ts)


def _handle_list(say, thread_ts):
    tasks = run_async(load_all_tasks())
    if not tasks:
        say(text="No scheduled tasks configured. Use `task add` to create one.", thread_ts=thread_ts)
        return

    from src.slack.formatters import task_list_blocks
    blocks = task_list_blocks(tasks)
    say(blocks=blocks, text=f"{len(tasks)} task(s)", thread_ts=thread_ts)


def _handle_remove(name, say, thread_ts):
    deleted = run_async(delete_task(name))
    if not deleted:
        say(text=f"Task `{name}` not found.", thread_ts=thread_ts)
        return

    try:
        from src.tasks.scheduler import remove_task_from_scheduler
        from src.scheduler.jobs import get_scheduler
        scheduler = get_scheduler()
        if scheduler:
            remove_task_from_scheduler(scheduler, name)
    except Exception:
        pass

    say(text=f":wastebasket: Task `{name}` removed.", thread_ts=thread_ts)


def _handle_pause(name, say, thread_ts):
    config = run_async(load_task(name))
    if not config:
        say(text=f"Task `{name}` not found.", thread_ts=thread_ts)
        return
    config.is_paused = True
    run_async(save_task(config))

    try:
        from src.tasks.scheduler import remove_task_from_scheduler
        from src.scheduler.jobs import get_scheduler
        scheduler = get_scheduler()
        if scheduler:
            remove_task_from_scheduler(scheduler, name)
    except Exception:
        pass

    say(text=f":pause_button: Task `{name}` paused.", thread_ts=thread_ts)


def _handle_resume(name, say, thread_ts):
    config = run_async(load_task(name))
    if not config:
        say(text=f"Task `{name}` not found.", thread_ts=thread_ts)
        return
    config.is_paused = False
    run_async(save_task(config))

    try:
        from src.tasks.scheduler import add_task_to_scheduler
        from src.scheduler.jobs import get_scheduler
        scheduler = get_scheduler()
        if scheduler:
            add_task_to_scheduler(scheduler, config)
    except Exception:
        pass

    say(text=f":arrow_forward: Task `{name}` resumed.", thread_ts=thread_ts)


def _handle_check(name, say, thread_ts):
    """Run task immediately and report results inline."""
    config = run_async(load_task(name))
    if not config:
        say(text=f"Task `{name}` not found.", thread_ts=thread_ts)
        return

    say(text=f":hourglass_flowing_sand: Running `{name}`...", thread_ts=thread_ts)

    from src.slack.app import get_slack_client
    from src.tasks.pipeline import run_task

    slack_client = get_slack_client()
    # Force always_report for manual check
    original_always = config.always_report
    config.always_report = True
    result = run_async(run_task(config, slack_client))
    config.always_report = original_always

    if result.status == "error":
        say(
            text=f":warning: Task `{name}` failed: {result.error_message}",
            thread_ts=thread_ts,
        )
    elif result.status == "no_data":
        say(
            text=f":grey_question: Task `{name}`: no data returned.",
            thread_ts=thread_ts,
        )
    else:
        emoji = ":bell:" if result.alerted else ":white_check_mark:"
        text = f"{emoji} Task `{name}` — {result.summary or 'completed'}"
        if result.alerted:
            text += f"\nAlert posted to <#{config.target_channel}>"
        say(text=text, thread_ts=thread_ts)


def _handle_history(name, say, thread_ts):
    """Show last 10 runs for a task."""
    from sqlalchemy import select
    from src.db.models import TaskRun

    config = run_async(load_task(name))
    if not config:
        say(text=f"Task `{name}` not found.", thread_ts=thread_ts)
        return

    async def _load():
        async with async_session() as session:
            stmt = (
                select(TaskRun)
                .where(TaskRun.task_name == name)
                .order_by(TaskRun.ran_at.desc())
                .limit(10)
            )
            result = await session.execute(stmt)
            return result.scalars().all()

    from src.db.database import async_session
    runs = run_async(_load())

    if not runs:
        say(text=f"No run history for task `{name}`.", thread_ts=thread_ts)
        return

    lines = [f":clock1: *Task `{name}` — Last {len(runs)} run(s):*"]
    for r in runs:
        ts = r.ran_at.strftime("%Y-%m-%d %H:%M") if r.ran_at else "?"
        status_icon = {
            "success": ":white_check_mark:",
            "error": ":x:",
            "no_data": ":grey_question:",
        }.get(r.status, ":grey_question:")
        alert = " :bell:" if r.alerted else ""
        line = f"{status_icon} {ts} — {r.status}{alert}"
        if r.summary:
            summary = r.summary if len(r.summary) <= 80 else r.summary[:77] + "..."
            line += f" — _{summary}_"
        if r.error_message:
            err = r.error_message if len(r.error_message) <= 80 else r.error_message[:77] + "..."
            line += f" — `{err}`"
        lines.append(line)

    say(text="\n".join(lines), thread_ts=thread_ts)


def _handle_update_schedule(name, schedule_raw, say, thread_ts):
    config = run_async(load_task(name))
    if not config:
        say(text=f"Task `{name}` not found.", thread_ts=thread_ts)
        return

    parsed = parse_schedule(schedule_raw)
    if not parsed:
        say(
            text=f"Could not parse schedule: `{schedule_raw}`",
            thread_ts=thread_ts,
        )
        return

    config.schedule_raw = schedule_raw
    config.schedule_type = parsed.schedule_type
    config.schedule_params = parsed.schedule_params
    run_async(save_task(config))

    if not config.is_paused:
        try:
            from src.tasks.scheduler import add_task_to_scheduler
            from src.scheduler.jobs import get_scheduler
            scheduler = get_scheduler()
            if scheduler:
                add_task_to_scheduler(scheduler, config)
        except Exception:
            pass

    say(text=f":gear: Task `{name}` schedule updated to: {parsed.description}", thread_ts=thread_ts)


def _handle_update_channel(name, channel, say, thread_ts):
    config = run_async(load_task(name))
    if not config:
        say(text=f"Task `{name}` not found.", thread_ts=thread_ts)
        return

    config.target_channel = channel
    run_async(save_task(config))
    say(text=f":gear: Task `{name}` channel updated to <#{channel}>", thread_ts=thread_ts)


def _handle_update_instruction(name, instruction, say, thread_ts):
    config = run_async(load_task(name))
    if not config:
        say(text=f"Task `{name}` not found.", thread_ts=thread_ts)
        return

    config.instruction = instruction
    run_async(save_task(config))
    say(text=f":gear: Task `{name}` instruction updated: _{instruction}_", thread_ts=thread_ts)
