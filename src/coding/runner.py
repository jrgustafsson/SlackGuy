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


async def run_claude_code(
    worktree_dir: str,
    prompt: str,
    timeout_minutes: int | None = None,
) -> CodingResult:
    """Run Claude Code CLI in the given directory and return the result."""
    if timeout_minutes is None:
        timeout_minutes = settings.coding_default_timeout_minutes

    allowed_tools = settings.coding_allowed_tools

    cmd = [
        "claude",
        "-p", prompt,
        "--output-format", "json",
        "--max-turns", "50",
        "--allowedTools", allowed_tools,
    ]

    logger.info(
        "Starting Claude Code in %s (timeout=%dm, tools=%s)",
        worktree_dir, timeout_minutes, allowed_tools,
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

    # Parse JSON output to extract cost info
    cost = 0.0
    try:
        data = json.loads(stdout)
        cost = data.get("cost_usd", 0.0) or 0.0
    except (json.JSONDecodeError, TypeError):
        pass

    return CodingResult(
        success=proc.returncode == 0,
        exit_code=proc.returncode,
        stdout=stdout,
        stderr=stderr,
        duration_seconds=elapsed,
        cost_usd=cost,
    )


def _build_env() -> dict[str, str]:
    """Build environment for Claude Code subprocess."""
    import os

    env = os.environ.copy()
    # Ensure API key is available
    if settings.anthropic_api_key:
        env["ANTHROPIC_API_KEY"] = settings.anthropic_api_key
    # Disable interactive prompts
    env["CI"] = "true"
    return env
