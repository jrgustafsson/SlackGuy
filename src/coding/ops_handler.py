"""Slack command handler for Docker Compose instance management.

Requires:
  - Docker socket mounted: /var/run/docker.sock:/var/run/docker.sock
  - Project directory mounted: .:/project:ro
  - Docker CLI + compose plugin installed in container
"""

import logging
import os
import re
import subprocess

from src.config import settings

logger = logging.getLogger(__name__)

# Parse: ops <action> [instance]
_OPS_RE = re.compile(
    r"^ops\s+(up|down|restart|ps|logs|instances)\s*(\S*)\s*$",
    re.IGNORECASE,
)

_COMPOSE_FILE = "docker-compose.yml"


def _project_dir() -> str:
    return settings.ops_project_dir


def _is_available() -> bool:
    """Check if Docker socket and project directory are mounted."""
    return (
        os.path.exists("/var/run/docker.sock")
        and os.path.isdir(_project_dir())
        and os.path.isfile(os.path.join(_project_dir(), _COMPOSE_FILE))
    )


def _discover_instances() -> list[str]:
    """Discover instances by finding .env.* files in the project directory."""
    instances = []
    project = _project_dir()
    for name in sorted(os.listdir(project)):
        if name.startswith(".env.") and not name.endswith(".example"):
            instance = name[5:]  # strip ".env." prefix
            if instance:
                instances.append(instance)
    return instances


def _env_file_for(instance: str) -> str | None:
    """Return the .env file path for an instance, or None if not found."""
    path = os.path.join(_project_dir(), f".env.{instance}")
    if os.path.isfile(path):
        return path
    return None


def _run_compose(args: list[str], env_file: str | None = None, timeout: int = 60) -> tuple[int, str, str]:
    """Run a docker compose command. Returns (returncode, stdout, stderr)."""
    cmd = ["docker", "compose", "-f", os.path.join(_project_dir(), _COMPOSE_FILE)]
    if env_file:
        cmd.extend(["--env-file", env_file])
    cmd.extend(args)

    logger.info("ops: running %s", " ".join(cmd))
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            cwd=_project_dir(),
        )
        if result.returncode != 0:
            logger.warning("ops: command failed (rc=%d): %s", result.returncode, result.stderr[:500])
        return result.returncode, result.stdout, result.stderr
    except subprocess.TimeoutExpired:
        logger.warning("ops: command timed out after %ds", timeout)
        return -1, "", f"Command timed out after {timeout}s"
    except Exception as e:
        logger.exception("ops: command error")
        return -1, "", str(e)


def handle_ops(text: str, user_id: str, channel_id: str, say, thread_ts=None):
    """Dispatch ops subcommands."""
    if not _is_available():
        say(
            text=(
                ":warning: Ops commands not available.\n"
                "Requires Docker socket and project directory mounts in `docker-compose.yml`:\n"
                "```\n"
                "volumes:\n"
                "  - /var/run/docker.sock:/var/run/docker.sock\n"
                "  - .:/project:ro\n"
                "```"
            ),
            thread_ts=thread_ts,
        )
        return

    cleaned = text.strip()

    # List instances
    if re.match(r"^ops\s*$", cleaned, re.IGNORECASE) or re.match(
        r"^ops\s+instances?\s*$", cleaned, re.IGNORECASE
    ):
        _handle_instances(say, thread_ts)
        return

    m = _OPS_RE.match(cleaned)
    if not m:
        say(
            text=(
                "Usage:\n"
                "• `ops instances` — list available instances\n"
                "• `ops up [instance]` — start instance (or all)\n"
                "• `ops down [instance]` — stop instance (or all)\n"
                "• `ops restart [instance]` — restart instance (or all)\n"
                "• `ops ps [instance]` — show running containers\n"
                "• `ops logs [instance]` — show recent logs (last 20 lines)\n"
            ),
            thread_ts=thread_ts,
        )
        return

    action = m.group(1).lower()
    instance = m.group(2).strip() if m.group(2) else ""

    if action == "instances":
        _handle_instances(say, thread_ts)
    elif action == "up":
        _handle_up(instance, say, thread_ts)
    elif action == "down":
        _handle_down(instance, say, thread_ts)
    elif action == "restart":
        _handle_restart(instance, say, thread_ts)
    elif action == "ps":
        _handle_ps(instance, say, thread_ts)
    elif action == "logs":
        _handle_logs(instance, say, thread_ts)


def _handle_instances(say, thread_ts):
    instances = _discover_instances()
    if not instances:
        say(text="No instances found. Looking for `.env.<name>` files in the project directory.", thread_ts=thread_ts)
        return

    lines = [f":file_folder: *Instances ({len(instances)}):*"]
    for inst in instances:
        lines.append(f"  • `{inst}` — `.env.{inst}`")
    say(text="\n".join(lines), thread_ts=thread_ts)


def _resolve_targets(instance: str, say, thread_ts) -> list[tuple[str, str | None]]:
    """Resolve instance name(s) to (display_name, env_file) pairs.

    Returns empty list if the instance is invalid (error already posted).
    """
    if not instance:
        # All instances
        instances = _discover_instances()
        if not instances:
            say(text="No instances found (no `.env.<name>` files).", thread_ts=thread_ts)
            return []
        return [(inst, _env_file_for(inst)) for inst in instances]

    env_file = _env_file_for(instance)
    if not env_file:
        instances = _discover_instances()
        hint = f" Available: {', '.join(f'`{i}`' for i in instances)}" if instances else ""
        say(text=f"Instance `{instance}` not found (no `.env.{instance}` file).{hint}", thread_ts=thread_ts)
        return []
    return [(instance, env_file)]


def _handle_up(instance: str, say, thread_ts):
    targets = _resolve_targets(instance, say, thread_ts)
    if not targets:
        return

    scope = f"`{instance}`" if instance else f"all ({len(targets)})"
    say(text=f":arrow_up: Starting {scope}...", thread_ts=thread_ts)

    for name, env_file in targets:
        rc, stdout, stderr = _run_compose(["up", "-d", "--build"], env_file=env_file, timeout=300)
        if rc == 0:
            say(text=f":white_check_mark: `{name}` is up.", thread_ts=thread_ts)
        else:
            err = stderr[:300] if stderr else "unknown error"
            say(text=f":x: `{name}` failed to start: `{err}`", thread_ts=thread_ts)


def _handle_down(instance: str, say, thread_ts):
    targets = _resolve_targets(instance, say, thread_ts)
    if not targets:
        return

    scope = f"`{instance}`" if instance else f"all ({len(targets)})"
    say(text=f":arrow_down: Stopping {scope}...", thread_ts=thread_ts)

    for name, env_file in targets:
        rc, stdout, stderr = _run_compose(["down"], env_file=env_file, timeout=120)
        if rc == 0:
            say(text=f":white_check_mark: `{name}` is down.", thread_ts=thread_ts)
        else:
            err = stderr[:300] if stderr else "unknown error"
            say(text=f":x: `{name}` failed to stop: `{err}`", thread_ts=thread_ts)


def _handle_restart(instance: str, say, thread_ts):
    targets = _resolve_targets(instance, say, thread_ts)
    if not targets:
        return

    scope = f"`{instance}`" if instance else f"all ({len(targets)})"
    say(text=f":arrows_counterclockwise: Restarting {scope}...", thread_ts=thread_ts)

    for name, env_file in targets:
        rc, stdout, stderr = _run_compose(["down"], env_file=env_file, timeout=120)
        if rc != 0:
            err = stderr[:300] if stderr else "unknown error"
            say(text=f":x: `{name}` failed to stop: `{err}`", thread_ts=thread_ts)
            continue
        rc, stdout, stderr = _run_compose(["up", "-d", "--build"], env_file=env_file, timeout=300)
        if rc == 0:
            say(text=f":white_check_mark: `{name}` restarted.", thread_ts=thread_ts)
        else:
            err = stderr[:300] if stderr else "unknown error"
            say(text=f":x: `{name}` failed to start: `{err}`", thread_ts=thread_ts)


def _handle_ps(instance: str, say, thread_ts):
    targets = _resolve_targets(instance, say, thread_ts)
    if not targets:
        return

    for name, env_file in targets:
        rc, stdout, stderr = _run_compose(["ps", "--format", "table"], env_file=env_file)
        if rc == 0 and stdout.strip():
            say(text=f"*`{name}` containers:*\n```\n{stdout.strip()}\n```", thread_ts=thread_ts)
        elif rc == 0:
            say(text=f"`{name}`: no containers running.", thread_ts=thread_ts)
        else:
            say(text=f"`{name}`: could not get status.", thread_ts=thread_ts)


def _handle_logs(instance: str, say, thread_ts):
    targets = _resolve_targets(instance, say, thread_ts)
    if not targets:
        return

    for name, env_file in targets:
        rc, stdout, stderr = _run_compose(
            ["logs", "--tail", "20", "--no-color"], env_file=env_file, timeout=30,
        )
        output = stdout.strip() or stderr.strip()
        if output:
            # Truncate for Slack (3000 char block limit)
            if len(output) > 2800:
                output = output[-2800:]
            say(text=f"*`{name}` logs (last 20 lines):*\n```\n{output}\n```", thread_ts=thread_ts)
        else:
            say(text=f"`{name}`: no logs available.", thread_ts=thread_ts)
