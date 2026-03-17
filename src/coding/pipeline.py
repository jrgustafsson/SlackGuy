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
    GitCredentials,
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
_DEVOPS_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
_semaphore: asyncio.Semaphore | None = None


async def _build_git_credentials(devops_config) -> GitCredentials:
    """Build GitCredentials from the DevOps config.

    PAT: embedded in clone URL (simple, works everywhere).
    Service principal: acquire a bearer token via MSAL, pass via git http.extraHeader.
    """
    org = devops_config.organization

    if devops_config.auth_method == "pat" and devops_config.pat:
        logger.info("Git auth: using PAT")
        return GitCredentials(org=org, auth_method="pat", pat=devops_config.pat)

    if devops_config.auth_method == "service_principal":
        import msal

        logger.info("Git auth: acquiring bearer token via service principal")
        app = msal.ConfidentialClientApplication(
            client_id=devops_config.client_id,
            client_credential=devops_config.client_secret,
            authority=f"https://login.microsoftonline.com/{devops_config.tenant_id}",
        )
        result = app.acquire_token_for_client(
            scopes=[f"{_DEVOPS_RESOURCE}/.default"]
        )
        if "access_token" not in result:
            error = result.get("error_description", result.get("error", "Unknown"))
            raise RuntimeError(f"Git auth: service principal token acquisition failed: {error}")

        logger.info("Git auth: bearer token acquired")
        return GitCredentials(
            org=org, auth_method="bearer", bearer_token=result["access_token"],
        )

    raise RuntimeError(
        "Git auth: no credentials available. "
        "Set AZURE_DEVOPS_PAT or configure service principal "
        "(AZURE_DEVOPS_TENANT_ID + CLIENT_ID + CLIENT_SECRET)."
    )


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

    logger.info(
        "Coding pipeline '%s': starting (project=%s, repo=%s, tag=%s)",
        config.name, config.project, config.repo or "(auto-detect)", config.tag,
    )

    client = DevOpsClient(devops_config)
    await client.authenticate()

    try:
        if specific_work_item_id:
            logger.info("Coding pipeline '%s': fetching specific WI #%d", config.name, specific_work_item_id)
            work_items = [await client.get_work_item_detail(config.project, specific_work_item_id)]
        else:
            work_items = await _find_eligible_work_items(client, config)

        if not work_items:
            logger.info("Coding pipeline '%s': no eligible work items found", config.name)
            return []

        logger.info("Coding pipeline '%s': %d eligible work item(s)", config.name, len(work_items))
        results = []
        for wi in work_items:
            wi_id = wi.get("id", 0)
            wi_fields = wi.get("fields", {})
            logger.info(
                "Coding pipeline '%s': processing WI #%d '%s' (state=%s, tags=%s, area=%s)",
                config.name, wi_id,
                wi_fields.get("System.Title", "?"),
                wi_fields.get("System.State", "?"),
                wi_fields.get("System.Tags", ""),
                wi_fields.get("System.AreaPath", ""),
            )
            result = await _process_work_item(config, wi, client, devops_config, slack_client)
            logger.info(
                "Coding pipeline '%s': WI #%d result — status=%s, repo=%s, branch=%s, "
                "files=%d, duration=%ds, pr=%s, error=%s",
                config.name, result.work_item_id, result.status,
                result.branch_name.split("/")[0] if "/" in result.branch_name else "?",
                result.branch_name, result.files_changed, result.duration_seconds,
                result.pr_url or "(none)", result.error_message or "(none)",
            )
            results.append(result)
            await _record_run(config.name, result)

        return results
    finally:
        await client.close()


async def _find_eligible_work_items(
    client, config: CodingTaskConfig
) -> list[dict]:
    """Find work items with the configured tag that are eligible for coding.

    Eligible = in a pickup state AND not already successfully processed.
    """
    tag = config.tag
    pickup_states = [s.strip() for s in settings.coding_wi_pickup_states.split(",") if s.strip()]
    state_list = ", ".join(f"'{s}'" for s in pickup_states)

    wiql = (
        f"SELECT [System.Id] FROM WorkItems "
        f"WHERE [System.Tags] CONTAINS '{tag}' "
        f"AND [System.State] IN ({state_list}) "
        f"ORDER BY [System.CreatedDate] ASC"
    )
    logger.info("Coding WI query: states=%s, tag=%s", pickup_states, tag)
    items = await client.query_work_items(config.project, wiql, top=5)

    if not items:
        return []

    # Check which work items were already successfully processed (have a PR)
    already_done = await _get_completed_work_item_ids(config.name)

    eligible = []
    for item in items:
        wi_id = item.get("id")

        # Skip if we already created a PR for this work item
        if wi_id in already_done:
            logger.info("Skipping WI #%d (already processed — has successful coding run)", wi_id)
            continue

        detail = await client.get_work_item_detail(config.project, wi_id)
        eligible.append(detail)

    return eligible


async def _get_completed_work_item_ids(task_name: str) -> set[int]:
    """Get work item IDs that were already successfully processed (status=success)."""
    from sqlalchemy import select

    async with async_session() as session:
        stmt = (
            select(CodingRun.work_item_id)
            .where(
                CodingRun.task_name == task_name,
                CodingRun.status == "success",
            )
        )
        result = await session.execute(stmt)
        return {row[0] for row in result.all()}


async def _resolve_repo(
    config: CodingTaskConfig,
    work_item: dict,
    devops_client,
) -> str | None:
    """Determine which repo to use for a work item.

    Resolution order:
    1. config.repo — if the coding task was set up with an explicit repo
    2. "repo:<name>" tag on the work item (explicit prefix)
    3. Tag-as-repo — any work item tag that matches a repo name (case-insensitive)
    4. Area path match — last segment of AreaPath matched against repo names
    5. Single-repo project — if the project has exactly one repo, use it

    Returns the repo name, or None if it can't be determined.
    """
    wi_id = work_item.get("id", 0)

    # 1. Explicit repo in config
    if config.repo:
        return config.repo

    fields = work_item.get("fields", {})
    tags_raw = fields.get("System.Tags", "")
    area_path = fields.get("System.AreaPath", "")

    # Parse tags once (Azure DevOps separates with semicolons)
    wi_tags = [t.strip() for t in tags_raw.split(";") if t.strip()] if tags_raw else []

    # 2. "repo:<name>" tag on the work item (explicit prefix)
    for tag in wi_tags:
        if tag.lower().startswith("repo:"):
            repo_name = tag[5:].strip()
            if repo_name:
                logger.info("WI #%d: repo from 'repo:' tag: %s", wi_id, repo_name)
                return repo_name

    # Fetch available repos for matching (needed for steps 3-5)
    try:
        repos = await devops_client.list_repositories(config.project)
        repo_names = [r.get("name", "") for r in repos]
    except Exception:
        logger.warning("Could not list repos for project %s", config.project)
        return None

    repo_names_lower = {name.lower(): name for name in repo_names}

    # 3. Tag-as-repo — any tag that matches a repo name
    #    e.g. work item tagged "autocode, iot-gateway" and repo named "iot-gateway"
    for tag in wi_tags:
        tag_lower = tag.lower()
        if tag_lower in repo_names_lower:
            matched = repo_names_lower[tag_lower]
            logger.info("WI #%d: repo from tag matching repo name: %s", wi_id, matched)
            return matched

    # 4. Area path match — e.g. "Oxiom\Backend" matches repo "Backend"
    if area_path and "\\" in area_path:
        area_leaf = area_path.rsplit("\\", 1)[-1].strip()
        if area_leaf.lower() in repo_names_lower:
            matched = repo_names_lower[area_leaf.lower()]
            logger.info("WI #%d: repo from area path '%s': %s", wi_id, area_path, matched)
            return matched

    # 5. Single-repo project
    if len(repo_names) == 1:
        logger.info("WI #%d: single repo in project: %s", wi_id, repo_names[0])
        return repo_names[0]

    logger.warning(
        "WI #%d: could not determine repo (area=%s, tags=%s, %d repos in project)",
        wi_id, area_path, tags_raw, len(repo_names),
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
        error_msg = (
            f"Could not determine repo for WI #{wi_id}. "
            f"Tags: '{fields.get('System.Tags', '')}', "
            f"AreaPath: '{fields.get('System.AreaPath', '')}'. "
            "Fix: add a tag matching a repo name, use 'repo:<name>' tag, "
            "set Area Path to match a repo, or specify repo in the coding task config."
        )
        logger.warning("WI #%d: %s", wi_id, error_msg)
        return PipelineResult(
            status="error",
            work_item_id=wi_id,
            work_item_title=title,
            error_message=error_msg,
        )

    logger.info("WI #%d: resolved repo '%s', branch will be '%s'", wi_id, repo, branch)

    # Notify Slack
    if slack_client and config.target_channel:
        try:
            slack_client.chat_postMessage(
                channel=config.target_channel,
                text=f":robot_face: Starting work on *#{wi_id}: {title}*\nRepo: {config.project}/{repo}",
            )
        except Exception:
            logger.debug("Failed to notify Slack about coding start")

    # Update work item state to "in progress"
    in_progress_state = settings.coding_wi_in_progress_state
    try:
        await devops_client.update_work_item(
            config.project, wi_id,
            fields={"System.State": in_progress_state},
            comment="KnowledgeBase bot is working on this via Claude Code.",
        )
        logger.info("WI #%d: state -> '%s'", wi_id, in_progress_state)
    except Exception:
        logger.warning("Could not update work item #%d state to '%s'", wi_id, in_progress_state, exc_info=True)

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
    org = devops_config.organization

    # Build git credentials from DevOps config (PAT or service principal bearer token)
    creds = await _build_git_credentials(devops_config)

    # Step 1: Clone/fetch repo
    logger.info("WI #%d [step 1/7]: cloning/fetching repo %s/%s (auth=%s)", wi_id, config.project, repo, creds.auth_method)
    repo_dir = await ensure_repo_cloned(config.project, repo, creds)

    # Step 2: Detect the remote default branch
    logger.info("WI #%d [step 2/7]: detecting default branch", wi_id)
    default_branch = await get_default_branch(repo_dir)
    logger.info("WI #%d: default branch = '%s'", wi_id, default_branch)

    # Step 3: Create worktree
    logger.info("WI #%d [step 3/7]: creating worktree for branch '%s' from origin/%s", wi_id, branch, default_branch)
    worktree_dir = await create_worktree(repo_dir, branch, f"origin/{default_branch}")

    try:
        # Step 4: Run Claude Code
        prompt = _build_prompt(wi_id, title, description)
        logger.info("WI #%d [step 4/7]: running Claude Code (prompt=%d chars, cwd=%s)", wi_id, len(prompt), worktree_dir)
        coding_result: CodingResult = await run_claude_code(worktree_dir, prompt)

        logger.info(
            "WI #%d: Claude Code finished — success=%s, exit=%d, duration=%ds, stdout=%d chars, stderr=%d chars",
            wi_id, coding_result.success, coding_result.exit_code,
            coding_result.duration_seconds, len(coding_result.stdout), len(coding_result.stderr),
        )
        if not coding_result.success:
            logger.warning("WI #%d: Claude Code failed. stdout: %s", wi_id, coding_result.stdout[:1000])
            if coding_result.stderr:
                logger.warning("WI #%d: Claude Code stderr: %s", wi_id, coding_result.stderr[:500])
            return PipelineResult(
                status="error",
                work_item_id=wi_id,
                work_item_title=title,
                branch_name=branch,
                claude_output=coding_result.stdout[:2000],
                error_message=coding_result.stderr[:500] or f"Exit code {coding_result.exit_code}",
            )

        # Step 5: Commit and push
        logger.info("WI #%d [step 5/7]: committing and pushing to branch '%s'", wi_id, branch)
        files_changed = await commit_and_push(
            worktree_dir, branch,
            f"autocode: {title} (#{wi_id})",
            creds, config.project, repo,
        )

        if files_changed == 0:
            logger.info("WI #%d: no file changes after Claude Code run", wi_id)
            return PipelineResult(
                status="no_changes",
                work_item_id=wi_id,
                work_item_title=title,
                branch_name=branch,
                claude_output=coding_result.stdout[:2000],
            )

        logger.info("WI #%d: pushed %d file(s) to branch '%s'", wi_id, files_changed, branch)

        # Step 6: Create draft PR
        logger.info("WI #%d [step 6/7]: creating draft PR '%s' -> '%s'", wi_id, branch, default_branch)
        repos = await devops_client.list_repositories(config.project)
        repo_id = None
        for r in repos:
            if r.get("name", "").lower() == repo.lower():
                repo_id = r.get("id")
                break

        pr_url = ""
        if not repo_id:
            logger.warning("WI #%d: could not find repo ID for '%s' — PR not created", wi_id, repo)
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

            logger.info("WI #%d: draft PR created — id=%s, url=%s", wi_id, pr_id, pr_url)

            # Step 7: Update work item — comment PR link and move to done state
            done_state = settings.coding_wi_done_state
            logger.info("WI #%d [step 7/7]: commenting PR link and setting state -> '%s'", wi_id, done_state)
            try:
                await devops_client.update_work_item(
                    config.project, wi_id,
                    fields={"System.State": done_state},
                    comment=f"Draft PR created: {pr_url}",
                )
                logger.info("WI #%d: state -> '%s'", wi_id, done_state)
            except Exception:
                logger.warning("Could not update work item #%d state/comment", wi_id, exc_info=True)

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
