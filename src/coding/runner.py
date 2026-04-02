"""Claude Code CLI subprocess runner."""

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field

from src.config import settings

logger = logging.getLogger(__name__)


@dataclass
class CodingResult:
    success: bool
    exit_code: int
    stdout: str = ""
    stderr: str = ""
    files_changed: int = 0
    duration_seconds: int = 0
    cost_usd: float = 0.0
    session_id: str = ""
    result_text: str = ""  # parsed "result" field from JSON output


async def _execute_claude(
    cmd: list[str],
    worktree_dir: str,
    timeout_minutes: int,
) -> CodingResult:
    """Execute a Claude Code CLI command and return the result."""
    logger.info(
        "Starting Claude Code in %s (timeout=%dm)",
        worktree_dir, timeout_minutes,
    )

    start = time.monotonic()

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=worktree_dir,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=_build_env(),
    )

    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(),
            timeout=timeout_minutes * 60,
        )
    except asyncio.TimeoutError:
        logger.warning("Claude Code timed out after %d minutes, killing", timeout_minutes)
        proc.kill()
        await proc.communicate()
        elapsed = int(time.monotonic() - start)
        return CodingResult(
            success=False,
            exit_code=-1,
            stderr=f"Timed out after {timeout_minutes} minutes",
            duration_seconds=elapsed,
        )

    elapsed = int(time.monotonic() - start)
    stdout = stdout_bytes.decode(errors="replace")
    stderr = stderr_bytes.decode(errors="replace")

    logger.info(
        "Claude Code finished: exit=%d, duration=%ds, stdout=%d chars",
        proc.returncode, elapsed, len(stdout),
    )

    # Parse JSON output to extract cost, session_id, and result text
    cost = 0.0
    session_id = ""
    result_text = ""
    try:
        data = json.loads(stdout)
        cost = data.get("cost_usd", 0.0) or 0.0
        session_id = data.get("session_id", "") or ""
        result_text = data.get("result", "") or ""
    except (json.JSONDecodeError, TypeError):
        # If not valid JSON, treat raw stdout as result text
        result_text = stdout

    return CodingResult(
        success=proc.returncode == 0,
        exit_code=proc.returncode,
        stdout=stdout,
        stderr=stderr,
        duration_seconds=elapsed,
        cost_usd=cost,
        session_id=session_id,
        result_text=result_text,
    )


async def run_claude_code(
    worktree_dir: str,
    prompt: str,
    timeout_minutes: int | None = None,
    agent: str | None = None,
    max_turns: int = 50,
) -> CodingResult:
    """Run Claude Code CLI in the given directory and return the result.

    Args:
        agent: Name of a Claude Code agent (file must exist in worktree's
               .claude/agents/<name>.md). When set, Claude Code runs with
               the agent's persona and tools.
        max_turns: Maximum agentic turns (lower for review-only phases).
    """
    if timeout_minutes is None:
        timeout_minutes = settings.coding_default_timeout_minutes

    cmd = [
        "claude",
        "-p", prompt,
        "--output-format", "json",
        "--max-turns", str(max_turns),
        "--allowedTools", settings.coding_allowed_tools,
    ]

    if agent:
        cmd.extend(["--agent", agent])

    return await _execute_claude(cmd, worktree_dir, timeout_minutes)


async def resume_claude_code(
    worktree_dir: str,
    session_id: str,
    prompt: str,
    timeout_minutes: int | None = None,
) -> CodingResult:
    """Resume a Claude Code session with follow-up input."""
    if timeout_minutes is None:
        timeout_minutes = settings.coding_default_timeout_minutes

    cmd = [
        "claude",
        "-p", prompt,
        "--resume", session_id,
        "--output-format", "json",
        "--max-turns", "50",
        "--allowedTools", settings.coding_allowed_tools,
    ]

    return await _execute_claude(cmd, worktree_dir, timeout_minutes)


# Env vars that are safe for Claude Code to inherit (non-secret).
_SAFE_ENV_PREFIXES = (
    "PATH", "HOME", "USER", "LANG", "LC_", "TERM",
    "NODE_", "NPM_", "NVM_",
    "PYTHON", "VIRTUAL_ENV",
    "TMP", "TEMP", "TMPDIR",
    "XDG_", "SSL_CERT",
    "CODING_",  # our own coding config (non-secret)
)

# Secret env vars to ALWAYS strip — belt-and-suspenders on top of the allowlist.
_SECRET_PATTERNS = (
    "KEY", "TOKEN", "SECRET", "PASSWORD", "PAT",
    "CREDENTIAL", "AUTH",
    "SLACK_", "ANTHROPIC_", "GOOGLE_API", "VOYAGE_",
    "NEO4J_PASSWORD", "DB_PASSWORD", "DATABASE_URL",
    "AZURE_DEVOPS_PAT", "AZURE_DEVOPS_CLIENT_SECRET",
    "CONNECTOR_", "EXT_DB_",
)


def _build_env() -> dict[str, str]:
    """Build a minimal, secret-free environment for the Claude Code subprocess.

    Security: Instead of copying all env vars and trying to remove secrets,
    we start from an empty env and only add known-safe variables. This
    prevents any new secrets added to .env from leaking to Claude Code.

    Auth modes (CODING_CLAUDE_AUTH):
      "max" — Use Claude Code Max subscription. Requires a one-time
              `docker exec <bot> claude login` to store the session
              in the claude_auth volume. Default.
      "api" — Use ANTHROPIC_API_KEY from env. Burns API credits.
    """
    import os

    # Start with an empty env, only allowlist safe vars
    env: dict[str, str] = {}

    for key, value in os.environ.items():
        key_upper = key.upper()

        # Block anything that looks like a secret
        if any(pat in key_upper for pat in _SECRET_PATTERNS):
            continue

        # Only allow known-safe prefixes
        if any(key_upper.startswith(p) for p in _SAFE_ENV_PREFIXES):
            env[key] = value

    # Claude Code needs HOME to find its auth session in /root/.claude
    env.setdefault("HOME", os.environ.get("HOME", "/root"))
    # Ensure PATH is set so `git` and `node` are found
    env.setdefault("PATH", os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"))

    # Auth: inject API key only in "api" mode
    if settings.coding_claude_auth == "api" and settings.anthropic_api_key:
        env["ANTHROPIC_API_KEY"] = settings.anthropic_api_key

    return env
