"""Full coding pipeline: find work items -> worktree -> claude code -> PR -> update WI."""

import asyncio
import logging
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import unescape
from urllib.parse import quote

from sqlalchemy import delete

from src.coding.config import CodingTaskConfig
from src.coding.git_ops import (
    cleanup_worktree,
    commit_and_push,
    create_worktree,
    ensure_repo_cloned,
    get_default_branch,
)
from src.coding.runner import CodingResult, run_claude_code
from src.config import settings
from src.db.database import async_session
from src.db.models import CodingRun

logger = logging.getLogger(__name__)

_HISTORY_RETENTION_DAYS = 30
_semaphore: asyncio.Semaphore | None = None


def _get_semaphore() -> asyncio.Semaphore:
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(settings.coding_max_concurrent)
    return _semaphore


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:40] if slug else "work"


def _strip_html(html: str) -> str:
    """Strip HTML tags and unescape entities."""
    text = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return unescape(text).strip()


def _branch_name(work_item_id: int, title: str) -> str:
    return f"autocode/{work_item_id}-{_slugify(title)}"


@dataclass
class PipelineResult:
    status: str  # "success", "no_changes", "error", "skipped"
    work_item_id: int = 0
    work_item_title: str = ""
    branch_name: str = ""
    pr_url: str = ""
    files_changed: int = 0
    duration_seconds: int = 0
    claude_output: str = ""
    error_message: str = ""


async def run_coding_pipeline(
    config: CodingTaskConfig,
    slack_client=None,
    specific_work_item_id: int | None = None,
) -> list[PipelineResult]:
    """Run the full coding pipeline for a task config.

    If specific_work_item_id is set, only process that work item.
    Otherwise, query DevOps for eligible work items by tag.
    """
    from src.devops import get_config as get_devops_config
    from src.devops.client import DevOpsClient

    devops_config = get_devops_config()
    if not devops_config:
        logger.warning("Coding pipeline: Azure DevOps not configured")
        return [PipelineResult(status="error", error_message="Azure DevOps not configured")]

    if not devops_config.pat:
        logger.warning("Coding pipeline: PAT required for git clone/push (service principal not supported for git)")
        return [PipelineResult(
            status="error",
            error_message="Coding tasks require AZURE_DEVOPS_PAT with Code (Read & Write) scope",
        )]

    client = DevOpsClient(devops_config)
    await client.authenticate()

    try:
        if specific_work_item_id:
            work_items = [await client.get_work_item_detail(config.project, specific_work_item_id)]
        else:
            work_items = await _find_eligible_work_items(client, config)

        if not work_items:
            logger.info("Coding pipeline '%s': no eligible work items", config.name)
            return []

        results = []
        for wi in work_items:
            result = await _process_work_item(config, wi, client, devops_config, slack_client)
            results.append(result)
            await _record_run(config.name, result)

        return results
    finally:
        await client.close()


async def _find_eligible_work_items(
    client, config: CodingTaskConfig
) -> list[dict]:
    """Find work items with the configured tag that are eligible for coding."""
    tag = config.tag
    wiql = (
        f"SELECT [System.Id] FROM WorkItems "
        f"WHERE [System.Tags] CONTAINS '{tag}' "
        f"AND [System.State] IN ('New', 'To Do', 'Approved') "
        f"ORDER BY [System.CreatedDate] ASC"
    )
    items = await client.query_work_items(config.project, wiql, top=5)

    # Fetch full details for each and filter out already-processed ones
    eligible = []
    for item in items:
        wi_id = item.get("id")
        detail = await client.get_work_item_detail(config.project, wi_id)
        state = detail.get("fields", {}).get("System.State", "")
        if state in ("Active", "In Progress", "Closed", "Done", "Resolved"):
            logger.info("Skipping WI #%d (state=%s)", wi_id, state)
            continue
        eligible.append(detail)

    return eligible


async def _resolve_repo(
    config: CodingTaskConfig,
    work_item: dict,
    devops_client,
) -> str | None:
    """Determine which repo to use for a work item.

    Resolution order:
    1. config.repo — if the coding task was set up with an explicit repo
    2. "repo:<name>" tag on the work item
    3. Area path match — last segment of AreaPath matched against repo names
    4. Single-repo project — if the project has exactly one repo, use it

    Returns the repo name, or None if it can't be determined.
    """
    # 1. Explicit repo in config
    if config.repo:
        return config.repo

    fields = work_item.get("fields", {})
    tags_raw = fields.get("System.Tags", "")
    area_path = fields.get("System.AreaPath", "")

    # 2. "repo:<name>" tag on the work item
    if tags_raw:
        for tag in tags_raw.split(";"):
            tag = tag.strip()
            if tag.lower().startswith("repo:"):
                repo_name = tag[5:].strip()
                if repo_name:
                    logger.info("WI #%d: repo from tag: %s", work_item.get("id"), repo_name)
                    return repo_name

    # Fetch available repos for matching
    try:
        repos = await devops_client.list_repositories(config.project)
        repo_names = [r.get("name", "") for r in repos]
    except Exception:
        logger.warning("Could not list repos for project %s", config.project)
        return None

    # 3. Area path match — e.g. "Oxiom\Backend" matches repo "Backend"
    if area_path and "\\" in area_path:
        area_leaf = area_path.rsplit("\\", 1)[-1].strip()
        for name in repo_names:
            if name.lower() == area_leaf.lower():
                logger.info("WI #%d: repo from area path '%s': %s", work_item.get("id"), area_path, name)
                return name

    # 4. Single-repo project
    if len(repo_names) == 1:
        logger.info("WI #%d: single repo in project: %s", work_item.get("id"), repo_names[0])
        return repo_names[0]

    logger.warning(
        "WI #%d: could not determine repo (area=%s, tags=%s, %d repos in project)",
        work_item.get("id"), area_path, tags_raw, len(repo_names),
    )
    return None


async def _process_work_item(
    config: CodingTaskConfig,
    work_item: dict,
    devops_client,
    devops_config,
    slack_client=None,
) -> PipelineResult:
    """Process a single work item through the coding pipeline."""
    fields = work_item.get("fields", {})
    wi_id = work_item.get("id", 0)
    title = fields.get("System.Title", "Untitled")
    description_html = fields.get("System.Description", "")
    description = _strip_html(description_html) if description_html else ""
    branch = _branch_name(wi_id, title)

    logger.info("Processing work item #%d: %s", wi_id, title)
    start = time.monotonic()

    # Resolve which repo to use
    repo = await _resolve_repo(config, work_item, devops_client)
    if not repo:
        return PipelineResult(
            status="error",
            work_item_id=wi_id,
            work_item_title=title,
            error_message=(
                "Could not determine which repo to use. "
                "Set repo explicitly in the coding task config, "
                "or add a 'repo:<name>' tag to the work item, "
                "or set the Area Path to match a repo name."
            ),
        )

    # Notify Slack
    if slack_client and config.target_channel:
        try:
            slack_client.chat_postMessage(
                channel=config.target_channel,
                text=f":robot_face: Starting work on *#{wi_id}: {title}*\nRepo: {config.project}/{repo}",
            )
        except Exception:
            logger.debug("Failed to notify Slack about coding start")

    # Update work item state
    try:
        await devops_client.update_work_item(
            config.project, wi_id,
            fields={"System.State": "Active"},
            comment="KnowledgeBase bot is working on this via Claude Code.",
        )
    except Exception:
        logger.warning("Could not update work item #%d state", wi_id, exc_info=True)

    sem = _get_semaphore()
    async with sem:
        try:
            result = await _run_coding(
                config, repo, wi_id, title, description, branch, devops_client, devops_config,
            )
        except Exception as e:
            logger.exception("Coding pipeline error for WI #%d", wi_id)
            result = PipelineResult(
                status="error",
                work_item_id=wi_id,
                work_item_title=title,
                branch_name=branch,
                error_message=str(e)[:500],
                duration_seconds=int(time.monotonic() - start),
            )

    result.duration_seconds = int(time.monotonic() - start)

    # Notify Slack with result
    if slack_client and config.target_channel:
        _notify_result(slack_client, config, result)

    return result


async def _run_coding(
    config: CodingTaskConfig,
    repo: str,
    wi_id: int,
    title: str,
    description: str,
    branch: str,
    devops_client,
    devops_config,
) -> PipelineResult:
    """Core coding: clone, worktree, run Claude Code, commit, PR."""
    pat = devops_config.pat
    org = devops_config.organization

    # Clone/fetch repo
    repo_dir = await ensure_repo_cloned(config.project, repo, pat, org)

    # Detect the remote default branch (main, master, develop, etc.)
    default_branch = await get_default_branch(repo_dir)
    logger.info("WI #%d: using default branch '%s'", wi_id, default_branch)

    # Create worktree branching from the default branch
    worktree_dir = await create_worktree(repo_dir, branch, f"origin/{default_branch}")

    try:
        # Build prompt
        prompt = _build_prompt(wi_id, title, description)

        # Run Claude Code
        coding_result: CodingResult = await run_claude_code(worktree_dir, prompt)

        if not coding_result.success:
            return PipelineResult(
                status="error",
                work_item_id=wi_id,
                work_item_title=title,
                branch_name=branch,
                claude_output=coding_result.stdout[:2000],
                error_message=coding_result.stderr[:500] or f"Exit code {coding_result.exit_code}",
            )

        # Commit and push
        files_changed = await commit_and_push(
            worktree_dir, branch,
            f"autocode: {title} (#{wi_id})",
            pat, org, config.project, repo,
        )

        if files_changed == 0:
            return PipelineResult(
                status="no_changes",
                work_item_id=wi_id,
                work_item_title=title,
                branch_name=branch,
                claude_output=coding_result.stdout[:2000],
            )

        # Create draft PR
        repos = await devops_client.list_repositories(config.project)
        repo_id = None
        for r in repos:
            if r.get("name", "").lower() == repo.lower():
                repo_id = r.get("id")
                break

        pr_url = ""
        if repo_id:
            pr_data = await devops_client.create_pull_request(
                project=config.project,
                repo_id=repo_id,
                source_branch=branch,
                target_branch=default_branch,
                title=f"autocode: {title} (#{wi_id})",
                description=_build_pr_description(wi_id, title, description, files_changed),
                work_item_ids=[wi_id],
                is_draft=True,
            )
            pr_id = pr_data.get("pullRequestId", "")
            # Build web URL
            web_url = pr_data.get("url", "")
            if web_url and "/_apis/" in web_url:
                base = web_url.split("/_apis/")[0]
                pr_url = f"{base}/{quote(config.project)}/_git/{quote(repo)}/pullrequest/{pr_id}"
            else:
                pr_url = web_url

            # Comment on work item with PR link
            try:
                await devops_client.update_work_item(
                    config.project, wi_id,
                    comment=f"Draft PR created: {pr_url}",
                )
            except Exception:
                logger.debug("Could not comment PR link on work item #%d", wi_id)

        return PipelineResult(
            status="success",
            work_item_id=wi_id,
            work_item_title=title,
            branch_name=branch,
            pr_url=pr_url,
            files_changed=files_changed,
            claude_output=coding_result.stdout[:2000],
        )

    finally:
        await cleanup_worktree(repo_dir, branch)


def _build_prompt(wi_id: int, title: str, description: str) -> str:
    parts = [
        f"Implement the following Azure DevOps work item #{wi_id}.",
        f"\nTitle: {title}",
    ]
    if description:
        parts.append(f"\nDescription:\n{description}")
    parts.append(
        "\n\nInstructions:"
        "\n- IMPORTANT: Only modify files within this repository working directory."
        "\n  Do NOT access, read, or write any files outside this directory."
        "\n  Do NOT attempt to read environment variables or configuration files"
        "\n  from parent directories."
        "\n- Read the existing code to understand the codebase before making changes."
        "\n- Make the minimum changes needed to implement this work item."
        "\n- Follow existing code patterns and conventions."
        "\n- Do not modify unrelated code."
        "\n- If the work item is unclear, implement the most reasonable interpretation."
    )
    return "\n".join(parts)


def _build_pr_description(
    wi_id: int, title: str, description: str, files_changed: int,
) -> str:
    lines = [
        f"## Work Item #{wi_id}: {title}",
        "",
    ]
    if description:
        lines.append(description[:500])
        lines.append("")
    lines.extend([
        f"Files changed: {files_changed}",
        "",
        "---",
        "Generated by KnowledgeBase bot via Claude Code.",
        "**This is a draft PR — human review required before merge.**",
    ])
    return "\n".join(lines)


def _notify_result(slack_client, config: CodingTaskConfig, result: PipelineResult) -> None:
    """Post result notification to Slack."""
    try:
        if result.status == "success":
            text = (
                f":white_check_mark: *Coding complete: #{result.work_item_id} {result.work_item_title}*\n"
                f"Branch: `{result.branch_name}` | Files: {result.files_changed} | "
                f"Duration: {result.duration_seconds}s"
            )
            if result.pr_url:
                text += f"\nDraft PR: {result.pr_url}"
        elif result.status == "no_changes":
            text = (
                f":grey_question: *No changes made: #{result.work_item_id} {result.work_item_title}*\n"
                f"Claude Code ran but produced no file changes."
            )
        else:
            text = (
                f":x: *Coding failed: #{result.work_item_id} {result.work_item_title}*\n"
                f"Error: {result.error_message or 'Unknown error'}"
            )

        slack_client.chat_postMessage(channel=config.target_channel, text=text)
    except Exception:
        logger.debug("Failed to notify Slack about coding result")


async def _record_run(task_name: str, result: PipelineResult) -> None:
    """Record coding run and clean up old history."""
    async with async_session() as session:
        cutoff = datetime.now(timezone.utc) - timedelta(days=_HISTORY_RETENTION_DAYS)
        await session.execute(
            delete(CodingRun).where(
                CodingRun.task_name == task_name,
                CodingRun.ran_at < cutoff,
            )
        )

        session.add(CodingRun(
            id=uuid.uuid4(),
            task_name=task_name,
            work_item_id=result.work_item_id,
            work_item_title=result.work_item_title,
            ran_at=datetime.now(timezone.utc),
            status=result.status,
            branch_name=result.branch_name,
            pr_url=result.pr_url,
            files_changed=result.files_changed,
            duration_seconds=result.duration_seconds,
            claude_output=result.claude_output[:5000] if result.claude_output else None,
            error_message=result.error_message,
        ))
        await session.commit()
