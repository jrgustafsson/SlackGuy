"""PR comment review pipeline — scan bot PRs for review comments and address them."""

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select

from src.coding.git_ops import (
    GitCredentials,
    cleanup_worktree,
    commit_and_push,
    create_worktree_existing_branch,
    ensure_repo_cloned,
)
from src.coding.runner import run_claude_code
from src.config import settings
from src.db.database import async_session
from src.db.models import BotConfig, CodingRun
from src.llm.prompts import CODING_PR_REVIEW_PROMPT

logger = logging.getLogger(__name__)

PR_REVIEW_STATE_PREFIX = "pr_review_state:"


@dataclass
class ReviewComment:
    thread_id: int
    comment_id: int
    author: str
    content: str
    file_path: str | None = None
    line_range: str | None = None


@dataclass
class PRReviewResult:
    pr_id: int
    pr_title: str
    project: str
    repo: str
    branch: str
    pr_url: str = ""
    comments_addressed: int = 0
    files_changed: int = 0
    error: str = ""


# ── State management ───────────────────────────────────────────────────


async def _load_review_state(project: str, repo: str, pr_id: int) -> dict:
    key = f"{PR_REVIEW_STATE_PREFIX}{project}/{repo}/{pr_id}"
    async with async_session() as session:
        row = await session.get(BotConfig, key)
        if row and row.value:
            return json.loads(row.value)
    return {"processed_thread_ids": [], "last_checked": ""}


async def _save_review_state(project: str, repo: str, pr_id: int, state: dict) -> None:
    key = f"{PR_REVIEW_STATE_PREFIX}{project}/{repo}/{pr_id}"
    value = json.dumps(state)
    async with async_session() as session:
        existing = await session.get(BotConfig, key)
        if existing:
            existing.value = value
        else:
            session.add(BotConfig(key=key, value=value))
        await session.commit()


async def _cleanup_stale_review_state(active_pr_keys: set[str]) -> int:
    """Remove review state entries for PRs that are no longer active."""
    cleaned = 0
    async with async_session() as session:
        stmt = select(BotConfig).where(BotConfig.key.startswith(PR_REVIEW_STATE_PREFIX))
        result = await session.execute(stmt)
        rows = result.scalars().all()
        for row in rows:
            suffix = row.key[len(PR_REVIEW_STATE_PREFIX):]
            if suffix not in active_pr_keys:
                await session.delete(row)
                cleaned += 1
        if cleaned:
            await session.commit()
            logger.info("Cleaned up %d stale PR review state entries", cleaned)
    return cleaned


# ── Comment extraction ─────────────────────────────────────────────────


def _extract_actionable_comments(
    threads: list[dict],
    bot_unique_name: str,
    processed_ids: list[int],
) -> list[ReviewComment]:
    """Filter PR threads to actionable human review comments."""
    comments = []
    processed_set = set(processed_ids)

    for thread in threads:
        thread_id = thread.get("id", 0)
        status = thread.get("status", "").lower() if thread.get("status") else "active"

        # Skip resolved/closed threads and already-processed ones
        if status in ("fixed", "closed", "byDesign", "wontFix"):
            continue
        if thread_id in processed_set:
            continue

        # Collect human text comments in this thread
        thread_comments = thread.get("comments", [])
        human_comments = []
        for c in thread_comments:
            # Skip system comments (status changes, votes, etc.)
            comment_type = c.get("commentType")
            if comment_type == "system" or comment_type == 2:
                continue

            # Skip bot's own comments
            author_info = c.get("author", {})
            unique_name = author_info.get("uniqueName", "")
            if bot_unique_name and unique_name.lower() == bot_unique_name.lower():
                continue

            content = c.get("content", "").strip()
            if not content:
                continue

            human_comments.append((c.get("id", 0), author_info.get("displayName", "reviewer"), content))

        if not human_comments:
            continue

        # Extract file context from threadContext
        ctx = thread.get("threadContext") or {}
        file_path = ctx.get("filePath")
        line_range = None
        right_start = ctx.get("rightFileStart")
        right_end = ctx.get("rightFileEnd")
        if right_start:
            start_line = right_start.get("line", "")
            end_line = right_end.get("line", "") if right_end else start_line
            if start_line:
                line_range = f"{start_line}-{end_line}" if end_line and end_line != start_line else str(start_line)

        # Take the latest human comment as the actionable one
        # (earlier ones may have been superseded by follow-ups)
        cid, author, content = human_comments[-1]
        comments.append(ReviewComment(
            thread_id=thread_id,
            comment_id=cid,
            author=author,
            content=content,
            file_path=file_path,
            line_range=line_range,
        ))

    return comments


# ── Prompt building ────────────────────────────────────────────────────


def _build_review_prompt(
    pr_title: str, wi_id: int, wi_title: str,
    comments: list[ReviewComment],
) -> str:
    lines = []
    for i, c in enumerate(comments, 1):
        loc = ""
        if c.file_path:
            loc = f"File: {c.file_path}"
            if c.line_range:
                loc += f", Lines: {c.line_range}"
            loc = f"[{loc}]\n   "
        lines.append(f"{i}. {loc}Reviewer ({c.author}): {c.content}")

    comments_block = "\n\n".join(lines)

    return CODING_PR_REVIEW_PROMPT.format(
        pr_title=pr_title,
        wi_id=wi_id,
        wi_title=wi_title,
        comments_block=comments_block,
    )


# ── Single PR review ──────────────────────────────────────────────────


async def _review_single_pr(
    pr: dict,
    project: str,
    repo_name: str,
    repo_id: str,
    devops_client,
    devops_config,
    creds: GitCredentials,
    slack_client=None,
) -> PRReviewResult:
    """Review comments on a single PR and push fixes."""
    pr_id = pr.get("pullRequestId", 0)
    pr_title = pr.get("title", "")
    source_ref = pr.get("sourceRefName", "")
    branch = source_ref.replace("refs/heads/", "")

    # Build the web URL for this PR
    pr_url = ""
    web_url = pr.get("url", "")
    if web_url and "/_apis/" in web_url:
        from urllib.parse import quote
        base = web_url.split("/_apis/")[0]
        pr_url = f"{base}/{quote(project)}/_git/{quote(repo_name)}/pullrequest/{pr_id}"

    result = PRReviewResult(
        pr_id=pr_id, pr_title=pr_title,
        project=project, repo=repo_name, branch=branch, pr_url=pr_url,
    )

    try:
        # Fetch comment threads
        threads = await devops_client.get_pr_threads(project, repo_id, pr_id)

        # Load processed state
        state = await _load_review_state(project, repo_name, pr_id)
        processed_ids = state.get("processed_thread_ids", [])

        # Identify the bot's identity from the PR creator
        bot_unique_name = pr.get("createdBy", {}).get("uniqueName", "")

        # Extract actionable comments
        comments = _extract_actionable_comments(threads, bot_unique_name, processed_ids)
        if not comments:
            return result

        logger.info(
            "PR #%d (%s/%s): %d new review comment(s) to address",
            pr_id, project, repo_name, len(comments),
        )

        # Look up the CodingRun for context (work item info)
        wi_id = 0
        wi_title = pr_title
        task_name = ""
        target_channel = ""
        async with async_session() as session:
            stmt = (
                select(CodingRun)
                .where(CodingRun.pr_url == pr_url, CodingRun.status == "success")
                .order_by(CodingRun.ran_at.desc())
                .limit(1)
            )
            db_result = await session.execute(stmt)
            run = db_result.scalars().first()
            if run:
                wi_id = run.work_item_id
                wi_title = run.work_item_title or pr_title
                task_name = run.task_name

        # Look up target channel from the coding task config
        if task_name:
            from src.coding.config import load_coding_task
            config = await load_coding_task(task_name)
            if config:
                target_channel = config.target_channel

        # Clone/fetch and create worktree on the existing PR branch
        repo_dir = await ensure_repo_cloned(project, repo_name, creds)
        worktree_dir = await create_worktree_existing_branch(repo_dir, branch)

        try:
            # Build prompt and run Claude Code
            prompt = _build_review_prompt(pr_title, wi_id, wi_title, comments)

            # Acquire semaphore for concurrency control
            from src.coding.pipeline import _get_semaphore
            sem = _get_semaphore()
            async with sem:
                coding_result = await run_claude_code(worktree_dir, prompt)

            if not coding_result.success:
                result.error = coding_result.stderr[:500] or f"Exit code {coding_result.exit_code}"
                logger.warning("PR #%d: Claude Code failed: %s", pr_id, result.error)
                return result

            # Commit and push
            commit_msg = f"autocode: address review feedback (#{wi_id})" if wi_id else "autocode: address review feedback"
            files_changed = await commit_and_push(
                worktree_dir, branch, commit_msg,
                creds, project, repo_name,
            )
            result.files_changed = files_changed

            if files_changed == 0:
                logger.info("PR #%d: no file changes after addressing comments", pr_id)

            # Reply on each addressed thread and mark as fixed
            addressed_thread_ids = []
            for comment in comments:
                try:
                    reply = (
                        f"Addressed in latest commit."
                        if files_changed > 0
                        else "Reviewed — no changes needed for this comment."
                    )
                    await devops_client.create_pr_comment(
                        project, repo_id, pr_id, comment.thread_id, reply,
                    )
                    if files_changed > 0:
                        await devops_client.update_pr_thread_status(
                            project, repo_id, pr_id, comment.thread_id, "fixed",
                        )
                    addressed_thread_ids.append(comment.thread_id)
                except Exception:
                    logger.warning(
                        "PR #%d: failed to reply/resolve thread %d",
                        pr_id, comment.thread_id, exc_info=True,
                    )

            result.comments_addressed = len(addressed_thread_ids)

            # Update processed state
            all_processed = list(set(processed_ids + addressed_thread_ids))
            await _save_review_state(project, repo_name, pr_id, {
                "processed_thread_ids": all_processed,
                "last_checked": datetime.now(timezone.utc).isoformat(),
            })

            # Notify Slack
            if slack_client and target_channel and result.comments_addressed > 0:
                _notify_review_result(slack_client, result, target_channel)

        finally:
            await cleanup_worktree(repo_dir, branch)

    except Exception as e:
        result.error = str(e)[:500]
        logger.exception("PR #%d: review failed", pr_id)

    return result


def _notify_review_result(slack_client, result: PRReviewResult, channel: str) -> None:
    try:
        text = (
            f":wrench: Addressed {result.comments_addressed} PR review comment(s) "
            f"on *{result.pr_title}*\n"
            f"Branch: `{result.branch}` | Files changed: {result.files_changed}"
        )
        if result.pr_url:
            text += f"\nPR: {result.pr_url}"
        slack_client.chat_postMessage(channel=channel, text=text)
    except Exception:
        logger.debug("Failed to notify Slack about PR review result")


# ── Main review cycle ──────────────────────────────────────────────────


async def run_pr_review_cycle(slack_client=None) -> list[PRReviewResult]:
    """Scan all bot-created active PRs for new review comments and address them."""
    from src.coding.pipeline import _build_git_credentials
    from src.devops import get_config as get_devops_config
    from src.devops.client import DevOpsClient

    devops_config = get_devops_config()
    if not devops_config:
        logger.debug("PR review: Azure DevOps not configured, skipping")
        return []

    client = DevOpsClient(devops_config)
    await client.authenticate()

    try:
        creds = await _build_git_credentials(devops_config)

        # Discover projects that have bot-created PRs
        projects = await _get_projects_with_coding_runs()
        if not projects:
            return []

        results = []
        active_pr_keys: set[str] = set()

        for project in projects:
            try:
                # Fetch all active PRs in the project
                prs = await client.get_pull_requests(project, status="active", top=100)

                # Filter to bot PRs (source branch starts with autocode/)
                bot_prs = [
                    pr for pr in prs
                    if pr.get("sourceRefName", "").startswith("refs/heads/autocode/")
                ]

                if not bot_prs:
                    continue

                logger.info("PR review: %d bot PR(s) in project '%s'", len(bot_prs), project)

                # Build repo_id lookup
                repos = await client.list_repositories(project)
                repo_lookup = {r.get("name", "").lower(): r.get("id", "") for r in repos}

                for pr in bot_prs:
                    repo_info = pr.get("repository", {})
                    repo_name = repo_info.get("name", "")
                    repo_id = repo_info.get("id", "") or repo_lookup.get(repo_name.lower(), "")
                    pr_id = pr.get("pullRequestId", 0)

                    if not repo_id:
                        continue

                    active_pr_keys.add(f"{project}/{repo_name}/{pr_id}")

                    result = await _review_single_pr(
                        pr, project, repo_name, repo_id,
                        client, devops_config, creds, slack_client,
                    )
                    results.append(result)

            except Exception:
                logger.exception("PR review: error scanning project '%s'", project)

        # Clean up stale review state
        await _cleanup_stale_review_state(active_pr_keys)

        return results

    finally:
        await client.close()


async def _get_projects_with_coding_runs() -> list[str]:
    """Get distinct projects that have successful coding runs with PRs."""
    async with async_session() as session:
        stmt = (
            select(CodingRun.project)
            .where(
                CodingRun.status == "success",
                CodingRun.pr_url.isnot(None),
                CodingRun.pr_url != "",
                CodingRun.project.isnot(None),
            )
            .distinct()
        )
        result = await session.execute(stmt)
        return [row[0] for row in result.all() if row[0]]
