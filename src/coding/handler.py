"""Slack command handler for coding tasks."""

import logging
import re
from datetime import datetime, timezone

from src.async_loop import run_async
from src.coding.config import (
    CodingTaskConfig,
    delete_coding_task,
    generate_task_name,
    load_all_coding_tasks,
    load_coding_task,
    save_coding_task,
)
from src.tasks.parser import parse_schedule

logger = logging.getLogger(__name__)

# Schedule fragment (reuse from tasks)
_SCHED = r"(?:every|daily|weekdays|cron)\s+[^:]+(?::\d{2})?"

# Parse: code add <project/repo> [tag:autocode] <schedule> [-> #channel]
# Supports quoted names for spaces: "My Project"/"My Repo" or "My Project/My Repo"
# Trailing colon after schedule is optional.
_ADD_RE = re.compile(
    rf'^code\s+add\s+"([^"]+)/([^"]+)"\s+(?:tag:(\S+)\s+)?({_SCHED}):?\s*(.*)$',
    re.IGNORECASE | re.DOTALL,
)
# Same but without quotes (simple names without spaces)
_ADD_SIMPLE_RE = re.compile(
    rf"^code\s+add\s+(\S+)/(\S+)\s+(?:tag:(\S+)\s+)?({_SCHED}):?\s*(.*)$",
    re.IGNORECASE | re.DOTALL,
)
# Project-only variant (no repo — auto-detect from work item)
_ADD_PROJECT_RE = re.compile(
    rf"^code\s+add\s+(\S+)\s+(?:tag:(\S+)\s+)?({_SCHED}):?\s*(.*)$",
    re.IGNORECASE | re.DOTALL,
)
# Parse: code <action> <name> [#id]
_ACTION_RE = re.compile(
    r"^code\s+(remove|delete|pause|resume|history|cancel)\s+(\S+)\s*$",
    re.IGNORECASE,
)
# Parse: code run <name> [#12345] [--interactive|-i]
_RUN_RE = re.compile(
    r"^code\s+run\s+(\S+)\s*(?:#(\d+))?\s*(?:--interactive|-i)?\s*$",
    re.IGNORECASE,
)
_RUN_INTERACTIVE_RE = re.compile(r"(?:--interactive|-i)\s*$", re.IGNORECASE)
# Parse optional "-> #channel" suffix
_CHANNEL_SUFFIX_RE = re.compile(
    r"\s*->\s*(?:<#(\w+)\|[^>]*>|#?(\S+))\s*$",
)


def _extract_channel(text: str, default_channel: str) -> tuple[str, str]:
    m = _CHANNEL_SUFFIX_RE.search(text)
    if m:
        channel = m.group(1) or m.group(2)
        cleaned = _CHANNEL_SUFFIX_RE.sub("", text).strip()
        return cleaned, channel
    return text, default_channel


def handle_coding_task(text: str, user_id: str, channel_id: str, say, thread_ts=None):
    """Dispatch coding task subcommands."""
    cleaned = text.strip()

    # List
    if re.match(r"^code\s*$", cleaned, re.IGNORECASE) or re.match(
        r"^code\s+(list|status)\s*$", cleaned, re.IGNORECASE
    ):
        _handle_list(say, thread_ts)
        return

    # Sessions
    if re.match(r"^code\s+sessions?\s*$", cleaned, re.IGNORECASE):
        _handle_sessions(say, thread_ts)
        return

    # Repos
    if re.match(r"^code\s+repos?\s*(.*)$", cleaned, re.IGNORECASE):
        _handle_repos(cleaned, say, thread_ts)
        return

    # Add (try quoted first for names with spaces, then simple, then project-only)
    m = _ADD_RE.match(cleaned) or _ADD_SIMPLE_RE.match(cleaned)
    if m:
        project = m.group(1).strip()
        repo = m.group(2).strip()
        tag = m.group(3) or "autocode"
        schedule_raw = m.group(4).strip()
        rest = m.group(5).strip() if m.group(5) else ""
        _handle_add(
            project, repo, tag, schedule_raw, rest,
            user_id, channel_id, say, thread_ts,
        )
        return

    # Project-only (no repo — auto-detect from work item)
    m = _ADD_PROJECT_RE.match(cleaned)
    if m:
        project = m.group(1).strip()
        tag = m.group(2) or "autocode"
        schedule_raw = m.group(3).strip()
        rest = m.group(4).strip() if m.group(4) else ""
        _handle_add(
            project, "", tag, schedule_raw, rest,
            user_id, channel_id, say, thread_ts,
        )
        return

    # Run
    m = _RUN_RE.match(cleaned)
    if m:
        name = m.group(1)
        wi_id = int(m.group(2)) if m.group(2) else None
        interactive = bool(_RUN_INTERACTIVE_RE.search(cleaned))
        _handle_run(name, wi_id, say, thread_ts, channel_id, interactive)
        return

    # Action commands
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
        elif action == "history":
            _handle_history(name, say, thread_ts)
        elif action == "cancel":
            _handle_cancel_session(name, say, thread_ts)
        return

    say(
        text=(
            "Usage:\n"
            '• `code add <project>/<repo> [tag:<tag>] <schedule> [-> #channel]`\n'
            '• `code add <project> tag:autocode every 6h` — auto-detect repo from work item\n'
            '• `code add "My Project/My Repo" tag:autocode every 6h` — quotes for spaces\n'
            "• `code list`\n"
            "• `code run <name>` — trigger immediate poll\n"
            "• `code run <name> #12345` — run for specific work item\n"
            "• `code run <name> #12345 --interactive` — interactive mode (Slack thread conversation)\n"
            "• `code sessions` — list active interactive sessions\n"
            "• `code pause/resume <name>`\n"
            "• `code remove <name>`\n"
            "• `code cancel <name>` — cancel an active interactive session\n"
            "• `code history <name>` — last 10 runs\n"
            "• `code repos [project]` — list available repos\n"
            "\n"
            "Schedules: `every 6h`, `daily 09:00`, `weekdays 14:00`, `cron 0 */6 * * *`"
        ),
        thread_ts=thread_ts,
    )


def _save_and_schedule(config: CodingTaskConfig) -> None:
    run_async(save_coding_task(config))
    try:
        from src.coding.scheduler import add_coding_task_to_scheduler
        from src.scheduler.jobs import get_scheduler
        scheduler = get_scheduler()
        if scheduler:
            add_coding_task_to_scheduler(scheduler, config)
    except Exception:
        logger.debug("Could not add coding task to scheduler (may not be running)")


def _handle_add(
    project: str, repo: str, tag: str, schedule_raw: str, rest: str,
    user_id: str, channel_id: str, say, thread_ts,
):
    # Resolve project name
    from src.devops import get_config as get_devops_config
    devops_config = get_devops_config()
    if not devops_config:
        say(text="Azure DevOps not configured.", thread_ts=thread_ts)
        return

    resolved = devops_config.resolve_project(project)
    if not resolved:
        say(text=f"Unknown project `{project}`.", thread_ts=thread_ts)
        return

    parsed = parse_schedule(schedule_raw)
    if not parsed:
        say(
            text=f"Could not parse schedule: `{schedule_raw}`\n"
                 "Try: `every 6h`, `daily 09:00`, `weekdays 14:00`",
            thread_ts=thread_ts,
        )
        return

    # Extract channel
    _, target_channel = _extract_channel(rest, channel_id)

    name = generate_task_name(resolved, repo)
    existing = run_async(load_coding_task(name))
    if existing:
        say(
            text=f"A coding task named `{name}` already exists. Remove it first.",
            thread_ts=thread_ts,
        )
        return

    config = CodingTaskConfig(
        name=name,
        project=resolved,
        repo=repo,
        tag=tag,
        schedule_raw=schedule_raw,
        schedule_type=parsed.schedule_type,
        schedule_params=parsed.schedule_params,
        target_channel=target_channel,
        created_by=user_id,
        created_at=datetime.now(timezone.utc).isoformat(),
    )
    _save_and_schedule(config)

    repo_display = f"{resolved}/{repo}" if repo else f"{resolved} (auto-detect repo)"
    say(
        text=(
            f":robot_face: Coding task added: `{name}`\n"
            f"Repo: {repo_display} | Tag: {tag} | Schedule: {parsed.description}\n"
            f"Channel: <#{target_channel}>"
        ),
        thread_ts=thread_ts,
    )


def _handle_list(say, thread_ts):
    tasks = run_async(load_all_coding_tasks())
    if not tasks:
        say(text="No coding tasks configured. Use `code add` to create one.", thread_ts=thread_ts)
        return

    from src.slack.formatters import coding_task_list_blocks
    blocks = coding_task_list_blocks(tasks)
    say(blocks=blocks, text=f"{len(tasks)} coding task(s)", thread_ts=thread_ts)


def _handle_repos(text: str, say, thread_ts):
    """List available repos from DevOps."""
    from src.devops import get_config as get_devops_config
    from src.devops.client import DevOpsClient

    devops_config = get_devops_config()
    if not devops_config:
        say(text="Azure DevOps not configured.", thread_ts=thread_ts)
        return

    m = re.search(r'repos?\s+"([^"]+)"', text, re.IGNORECASE) or \
        re.search(r"repos?\s+(\S+)", text, re.IGNORECASE)
    project_filter = m.group(1) if m else None

    projects = (
        [devops_config.resolve_project(project_filter) or project_filter]
        if project_filter
        else devops_config.projects
    )

    client = DevOpsClient(devops_config)
    run_async(client.authenticate())

    lines = []
    for project in projects:
        try:
            repos = run_async(client.list_repositories(project))
            display = devops_config.display_name(project)
            header = f"*{display}*:" if display != project else f"*{project}*:"
            lines.append(header)
            for r in repos:
                lines.append(f"  • `{r.get('name', '?')}`")
        except Exception:
            lines.append(f"*{project}*: could not list repos")

    run_async(client.close())
    say(text="\n".join(lines) if lines else "No repos found.", thread_ts=thread_ts)


def _handle_run(name: str, wi_id: int | None, say, thread_ts, channel_id: str = "", interactive: bool = False):
    config = run_async(load_coding_task(name))
    if not config:
        say(text=f"Coding task `{name}` not found.", thread_ts=thread_ts)
        return

    wi_label = f" for WI #{wi_id}" if wi_id else ""
    mode_label = " (interactive)" if interactive else ""
    say(text=f":hourglass_flowing_sand: Running `{name}`{wi_label}{mode_label}...", thread_ts=thread_ts)

    from src.slack.app import get_slack_client
    from src.coding.pipeline import run_coding_pipeline

    slack_client = get_slack_client()
    results = run_async(run_coding_pipeline(
        config, slack_client, wi_id,
        interactive=interactive,
        interactive_channel_id=channel_id,
    ))

    if not results:
        say(text=f"No eligible work items found for `{name}`.", thread_ts=thread_ts)
        return

    for r in results:
        if r.status == "success":
            text = (
                f":white_check_mark: #{r.work_item_id} {r.work_item_title}\n"
                f"Branch: `{r.branch_name}` | Files: {r.files_changed} | {r.duration_seconds}s"
            )
            if r.pr_url:
                text += f"\nDraft PR: {r.pr_url}"
        elif r.status == "no_changes":
            text = f":grey_question: #{r.work_item_id} {r.work_item_title} — no changes produced"
        elif r.status == "waiting_for_reply":
            text = f":speech_balloon: #{r.work_item_id} {r.work_item_title} — waiting for your reply in thread"
        else:
            text = f":x: #{r.work_item_id} {r.work_item_title} — {r.error_message or 'failed'}"
        say(text=text, thread_ts=thread_ts)


def _handle_remove(name, say, thread_ts):
    deleted = run_async(delete_coding_task(name))
    if not deleted:
        say(text=f"Coding task `{name}` not found.", thread_ts=thread_ts)
        return

    try:
        from src.coding.scheduler import remove_coding_task_from_scheduler
        from src.scheduler.jobs import get_scheduler
        scheduler = get_scheduler()
        if scheduler:
            remove_coding_task_from_scheduler(scheduler, name)
    except Exception:
        pass

    say(text=f":wastebasket: Coding task `{name}` removed.", thread_ts=thread_ts)


def _handle_pause(name, say, thread_ts):
    config = run_async(load_coding_task(name))
    if not config:
        say(text=f"Coding task `{name}` not found.", thread_ts=thread_ts)
        return
    config.is_paused = True
    run_async(save_coding_task(config))

    try:
        from src.coding.scheduler import remove_coding_task_from_scheduler
        from src.scheduler.jobs import get_scheduler
        scheduler = get_scheduler()
        if scheduler:
            remove_coding_task_from_scheduler(scheduler, name)
    except Exception:
        pass

    say(text=f":pause_button: Coding task `{name}` paused.", thread_ts=thread_ts)


def _handle_resume(name, say, thread_ts):
    config = run_async(load_coding_task(name))
    if not config:
        say(text=f"Coding task `{name}` not found.", thread_ts=thread_ts)
        return
    config.is_paused = False
    run_async(save_coding_task(config))

    try:
        from src.coding.scheduler import add_coding_task_to_scheduler
        from src.scheduler.jobs import get_scheduler
        scheduler = get_scheduler()
        if scheduler:
            add_coding_task_to_scheduler(scheduler, config)
    except Exception:
        pass

    say(text=f":arrow_forward: Coding task `{name}` resumed.", thread_ts=thread_ts)


def _handle_history(name, say, thread_ts):
    from sqlalchemy import select
    from src.db.models import CodingRun
    from src.db.database import async_session

    config = run_async(load_coding_task(name))
    if not config:
        say(text=f"Coding task `{name}` not found.", thread_ts=thread_ts)
        return

    async def _load():
        async with async_session() as session:
            stmt = (
                select(CodingRun)
                .where(CodingRun.task_name == name)
                .order_by(CodingRun.ran_at.desc())
                .limit(10)
            )
            result = await session.execute(stmt)
            return result.scalars().all()

    runs = run_async(_load())

    if not runs:
        say(text=f"No run history for coding task `{name}`.", thread_ts=thread_ts)
        return

    lines = [f":robot_face: *Coding task `{name}` — Last {len(runs)} run(s):*"]
    for r in runs:
        ts = r.ran_at.strftime("%Y-%m-%d %H:%M") if r.ran_at else "?"
        status_icon = {
            "success": ":white_check_mark:",
            "no_changes": ":grey_question:",
            "error": ":x:",
            "skipped": ":fast_forward:",
        }.get(r.status, ":grey_question:")
        line = f"{status_icon} {ts} — WI#{r.work_item_id} {r.status}"
        if r.files_changed:
            line += f" ({r.files_changed} files)"
        if r.pr_url:
            line += f" | <{r.pr_url}|PR>"
        if r.duration_seconds:
            line += f" | {r.duration_seconds}s"
        if r.error_message:
            err = r.error_message if len(r.error_message) <= 60 else r.error_message[:57] + "..."
            line += f" — `{err}`"
        lines.append(line)

    say(text="\n".join(lines), thread_ts=thread_ts)


def _handle_sessions(say, thread_ts):
    """List active interactive coding sessions."""
    from src.coding.pipeline import get_active_sessions

    sessions = run_async(get_active_sessions())
    if not sessions:
        say(text="No active interactive coding sessions.", thread_ts=thread_ts)
        return

    lines = [f":speech_balloon: *Active coding sessions ({len(sessions)}):*"]
    for s in sessions:
        ts = s.last_activity_at.strftime("%Y-%m-%d %H:%M") if s.last_activity_at else "?"
        state = s.conversation_state or "?"
        iterations = s.iteration_count or 0
        line = f"  • WI#{s.work_item_id} {s.work_item_title or ''} — {state} (iter={iterations}, last={ts})"
        if s.task_name:
            line = f"  • `{s.task_name}` " + line[4:]
        lines.append(line)

    say(text="\n".join(lines), thread_ts=thread_ts)


def _handle_cancel_session(name: str, say, thread_ts):
    """Cancel an active interactive session by task name or WI#."""
    from sqlalchemy import select
    from src.db.models import CodingRun
    from src.db.database import async_session

    async def _find_and_cancel():
        async with async_session() as session:
            # Try to find by task name first, then by WI ID
            stmt = (
                select(CodingRun)
                .where(
                    CodingRun.conversation_state.in_(["waiting_for_reply", "in_progress"]),
                )
            )
            # Check if name looks like a WI ID
            if name.startswith("#") and name[1:].isdigit():
                stmt = stmt.where(CodingRun.work_item_id == int(name[1:]))
            elif name.isdigit():
                stmt = stmt.where(CodingRun.work_item_id == int(name))
            else:
                stmt = stmt.where(CodingRun.task_name == name)

            result = await session.execute(stmt)
            run = result.scalars().first()

            if not run:
                return None
            return run.slack_channel_id, run.slack_thread_ts

    found = run_async(_find_and_cancel())
    if not found:
        say(text=f"No active interactive session found for `{name}`.", thread_ts=thread_ts)
        return

    channel_id, session_thread_ts = found
    if not channel_id or not session_thread_ts:
        say(text=f"Session found but missing thread info.", thread_ts=thread_ts)
        return

    from src.coding.pipeline import cancel_coding_session
    result = run_async(cancel_coding_session(channel_id, session_thread_ts))

    if result.status == "cancelled":
        say(
            text=f":stop_sign: Session cancelled for WI#{result.work_item_id} {result.work_item_title}.",
            thread_ts=thread_ts,
        )
    else:
        say(text=f":x: Failed to cancel: {result.error_message}", thread_ts=thread_ts)
