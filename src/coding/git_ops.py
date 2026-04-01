"""Git operations for coding tasks — clone, worktree, commit, push.

Supports two Azure DevOps auth methods for git:
  - PAT: embedded in clone/push URL (https://<pat>@dev.azure.com/...)
  - Service principal / bearer token: passed via git -c http.extraHeader
"""

import asyncio
import base64
import logging
import os
import re
from dataclasses import dataclass
from urllib.parse import quote

from src.config import settings

logger = logging.getLogger(__name__)

_SECRET_RE = re.compile(
    r"(https?://)([^@]+)(@dev\.azure\.com)"  # PAT in URL
    r"|"
    r"(Bearer\s+\S+)"  # Bearer token in header
    r"|"
    r"(Basic\s+\S+)"  # Basic auth
)


@dataclass
class GitCredentials:
    """Credentials for git clone/push. Supports PAT and bearer token."""
    org: str
    auth_method: str  # "pat" or "bearer"
    pat: str = ""
    bearer_token: str = ""

    def clone_url(self, project: str, repo: str) -> str:
        """Build the clone URL."""
        if self.auth_method == "pat" and self.pat:
            return f"https://{self.pat}@dev.azure.com/{quote(self.org)}/{quote(project)}/_git/{quote(repo)}"
        # For bearer, use plain URL — auth goes via http.extraHeader
        return f"https://dev.azure.com/{quote(self.org)}/{quote(project)}/_git/{quote(repo)}"

    def git_auth_args(self) -> list[str]:
        """Return git -c args needed for authentication (empty for PAT-in-URL)."""
        if self.auth_method == "bearer" and self.bearer_token:
            return ["-c", f"http.extraHeader=Authorization: Bearer {self.bearer_token}"]
        return []


def _sanitize_output(text: str) -> str:
    """Remove secrets (PATs, tokens) from log output."""
    return _SECRET_RE.sub(lambda m: "***" if not m.group(1) else f"{m.group(1)}***{m.group(3)}", text)


async def _run_git(
    args: list[str], cwd: str, timeout: int = 120,
    creds: GitCredentials | None = None,
) -> tuple[int, str, str]:
    """Run a git command as async subprocess. Returns (returncode, stdout, stderr)."""
    # Prepend auth args if using bearer token
    auth_args = creds.git_auth_args() if creds else []
    cmd = ["git"] + auth_args + args
    # Log without secrets
    log_args = [a for a in args[:4] if not a.startswith("http")]
    logger.info("git %s (cwd=%s, auth=%s)", " ".join(log_args), cwd, creds.auth_method if creds else "none")

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(), timeout=timeout
        )
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        raise TimeoutError(f"git {args[0]} timed out after {timeout}s")

    stdout = _sanitize_output(stdout_bytes.decode(errors="replace"))
    stderr = _sanitize_output(stderr_bytes.decode(errors="replace"))

    if proc.returncode != 0:
        logger.warning(
            "git %s failed (rc=%d): %s", args[0], proc.returncode, stderr[:500]
        )
    return proc.returncode, stdout, stderr


def _safe_dirname(name: str) -> str:
    """Make a filesystem-safe directory name (replace spaces with underscores)."""
    return re.sub(r"[^\w.-]+", "_", name).strip("_")


def _repo_dir(project: str, repo: str) -> str:
    return os.path.join(settings.coding_repos_dir, _safe_dirname(project), _safe_dirname(repo))


def _worktree_dir(repo_dir: str, branch_name: str) -> str:
    return os.path.join(repo_dir, ".worktrees", branch_name)


async def ensure_repo_cloned(
    project: str, repo: str, creds: GitCredentials,
) -> str:
    """Clone repo if missing, fetch if exists. Returns repo directory path."""
    repo_dir = _repo_dir(project, repo)

    if os.path.isdir(os.path.join(repo_dir, ".git")):
        logger.info("Repo exists, fetching: %s/%s", project, repo)
        rc, _, stderr = await _run_git(["fetch", "--all", "--prune"], cwd=repo_dir, creds=creds)
        if rc != 0:
            raise RuntimeError(f"git fetch failed: {stderr[:300]}")
        return repo_dir

    os.makedirs(os.path.dirname(repo_dir), exist_ok=True)
    url = creds.clone_url(project, repo)
    logger.info("Cloning %s/%s (shallow, auth=%s)", project, repo, creds.auth_method)
    rc, _, stderr = await _run_git(
        ["clone", "--depth", "1", url, repo_dir],
        cwd=os.path.dirname(repo_dir),
        timeout=300,
        creds=creds,
    )
    if rc != 0:
        raise RuntimeError(f"git clone failed: {_sanitize_output(stderr[:300])}")

    # Unshallow so worktrees work properly
    await _run_git(["fetch", "--unshallow"], cwd=repo_dir, timeout=300, creds=creds)
    return repo_dir


async def get_default_branch(repo_dir: str) -> str:
    """Detect the remote default branch (e.g. main, master, develop).

    Uses `git symbolic-ref refs/remotes/origin/HEAD` which is set on clone.
    Falls back to checking common branch names if HEAD isn't set.
    """
    # Try symbolic-ref first (set automatically by git clone)
    rc, stdout, _ = await _run_git(
        ["symbolic-ref", "refs/remotes/origin/HEAD"], cwd=repo_dir
    )
    if rc == 0 and stdout.strip():
        # Output is like "refs/remotes/origin/main"
        ref = stdout.strip()
        branch = ref.replace("refs/remotes/origin/", "")
        logger.info("Default branch (symbolic-ref): %s", branch)
        return branch

    # symbolic-ref not set — try `git remote set-head origin --auto` to detect it
    rc, _, _ = await _run_git(
        ["remote", "set-head", "origin", "--auto"], cwd=repo_dir
    )
    if rc == 0:
        rc2, stdout2, _ = await _run_git(
            ["symbolic-ref", "refs/remotes/origin/HEAD"], cwd=repo_dir
        )
        if rc2 == 0 and stdout2.strip():
            branch = stdout2.strip().replace("refs/remotes/origin/", "")
            logger.info("Default branch (auto-detected): %s", branch)
            return branch

    # Last resort: check which common names exist as remote branches
    for candidate in ("main", "master", "develop"):
        rc3, _, _ = await _run_git(
            ["rev-parse", "--verify", f"origin/{candidate}"], cwd=repo_dir
        )
        if rc3 == 0:
            logger.info("Default branch (fallback): %s", candidate)
            return candidate

    logger.warning("Could not detect default branch, falling back to 'main'")
    return "main"


async def create_worktree(
    repo_dir: str, branch_name: str, base_ref: str
) -> str:
    """Create a git worktree for the given branch. Returns worktree path."""
    wt_dir = _worktree_dir(repo_dir, branch_name)

    if os.path.isdir(wt_dir):
        logger.info("Worktree already exists: %s", wt_dir)
        return wt_dir

    os.makedirs(os.path.dirname(wt_dir), exist_ok=True)
    rc, _, stderr = await _run_git(
        ["worktree", "add", "-b", branch_name, wt_dir, base_ref],
        cwd=repo_dir,
    )
    if rc != 0:
        raise RuntimeError(f"git worktree add failed: {stderr[:300]}")

    logger.info("Created worktree: %s (branch=%s)", wt_dir, branch_name)
    return wt_dir


async def commit_and_push(
    worktree_dir: str, branch: str, message: str,
    creds: GitCredentials, project: str, repo: str,
) -> int:
    """Stage all changes, commit, and push. Returns number of files changed."""
    # Stage all
    rc, _, stderr = await _run_git(["add", "-A"], cwd=worktree_dir)
    if rc != 0:
        raise RuntimeError(f"git add failed: {stderr[:300]}")

    # Check if there are changes
    rc, stdout, _ = await _run_git(
        ["diff", "--cached", "--stat"], cwd=worktree_dir
    )
    if not stdout.strip():
        logger.info("No changes to commit in worktree")
        return 0

    # Count files
    rc2, stdout2, _ = await _run_git(
        ["diff", "--cached", "--name-only"], cwd=worktree_dir
    )
    files_changed = len([l for l in stdout2.strip().splitlines() if l.strip()])

    # Configure git user for commit
    await _run_git(
        ["config", "user.email", "bot@knowledgebase.local"], cwd=worktree_dir
    )
    await _run_git(
        ["config", "user.name", "KnowledgeBase Bot"], cwd=worktree_dir
    )

    # Commit
    rc, _, stderr = await _run_git(
        ["commit", "-m", message], cwd=worktree_dir
    )
    if rc != 0:
        raise RuntimeError(f"git commit failed: {stderr[:300]}")

    # Push — use authenticated URL for PAT, or plain URL + header for bearer
    push_url = creds.clone_url(project, repo)
    rc, _, stderr = await _run_git(
        ["push", push_url, f"HEAD:refs/heads/{branch}"],
        cwd=worktree_dir,
        timeout=120,
        creds=creds,
    )
    if rc != 0:
        raise RuntimeError(f"git push failed: {_sanitize_output(stderr[:300])}")

    logger.info("Pushed branch %s (%d files)", branch, files_changed)
    return files_changed


async def create_worktree_existing_branch(
    repo_dir: str, branch_name: str,
) -> str:
    """Create a git worktree for an existing remote branch. Returns worktree path.

    Unlike create_worktree() which creates a new branch from a base ref,
    this checks out a branch that already exists on the remote (e.g. for
    pushing follow-up commits to an existing PR branch).
    """
    wt_dir = _worktree_dir(repo_dir, branch_name)

    if os.path.isdir(wt_dir):
        logger.info("Worktree already exists, pulling latest: %s", wt_dir)
        await _run_git(["pull", "--ff-only"], cwd=wt_dir)
        return wt_dir

    os.makedirs(os.path.dirname(wt_dir), exist_ok=True)
    rc, _, stderr = await _run_git(
        ["worktree", "add", "-B", branch_name, wt_dir, f"origin/{branch_name}"],
        cwd=repo_dir,
    )
    if rc != 0:
        raise RuntimeError(f"git worktree add (existing branch) failed: {stderr[:300]}")

    logger.info("Created worktree (existing branch): %s (branch=%s)", wt_dir, branch_name)
    return wt_dir


async def cleanup_worktree(repo_dir: str, branch_name: str) -> None:
    """Remove a worktree and its local branch."""
    wt_dir = _worktree_dir(repo_dir, branch_name)

    if os.path.isdir(wt_dir):
        rc, _, stderr = await _run_git(
            ["worktree", "remove", "--force", wt_dir], cwd=repo_dir
        )
        if rc != 0:
            logger.warning("Failed to remove worktree %s: %s", wt_dir, stderr[:200])

    # Also delete the local branch
    await _run_git(["branch", "-D", branch_name], cwd=repo_dir)
    logger.info("Cleaned up worktree and branch: %s", branch_name)


async def cleanup_stale_worktrees(repo_dir: str) -> int:
    """Remove stale worktrees (orphaned from previous runs). Returns count removed."""
    rc, stdout, _ = await _run_git(["worktree", "list", "--porcelain"], cwd=repo_dir)
    if rc != 0:
        return 0

    count = 0
    for line in stdout.splitlines():
        if line.startswith("worktree "):
            wt_path = line.split(" ", 1)[1]
            if "/.worktrees/" in wt_path.replace("\\", "/"):
                rc2, _, _ = await _run_git(
                    ["worktree", "remove", "--force", wt_path], cwd=repo_dir
                )
                if rc2 == 0:
                    count += 1
    if count:
        logger.info("Cleaned up %d stale worktrees in %s", count, repo_dir)
    return count
