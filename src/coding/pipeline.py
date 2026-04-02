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

from sqlalchemy import delete, select

from src.coding.config import CodingTaskConfig
from src.coding.git_ops import (
    GitCredentials,
    cleanup_worktree,
    commit_and_push,
    create_worktree,
    ensure_repo_cloned,
    get_default_branch,
)
from src.coding.agents import (
    PlanResult,
    ReviewResult,
    SignOffResult,
    build_execution_prompt,
    build_planning_prompt,
    build_pr_description_with_agents,
    build_review_prompt,
    build_signoff_prompt,
    cleanup_agents_from_worktree,
    copy_agents_to_worktree,
    parse_plan_output,
    parse_review_output,
    parse_signoff_output,
)
from src.coding.runner import CodingResult, resume_claude_code, run_claude_code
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
    status: str  # "success", "no_changes", "error", "skipped", "waiting_for_reply"
    work_item_id: int = 0
    work_item_title: str = ""
    branch_name: str = ""
    pr_url: str = ""
    files_changed: int = 0
    duration_seconds: int = 0
    claude_output: str = ""
    error_message: str = ""
    # Interactive session fields
    session_id: str = ""
    worktree_path: str = ""
    slack_thread_ts: str = ""


async def run_coding_pipeline(
    config: CodingTaskConfig,
    slack_client=None,
    specific_work_item_id: int | None = None,
    interactive: bool = False,
    interactive_channel_id: str = "",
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
            result = await _process_work_item(
                config, wi, client, devops_config, slack_client,
                interactive=interactive, interactive_channel_id=interactive_channel_id,
            )
            logger.info(
                "Coding pipeline '%s': WI #%d result — status=%s, repo=%s, branch=%s, "
                "files=%d, duration=%ds, pr=%s, error=%s",
                config.name, result.work_item_id, result.status,
                result.branch_name.split("/")[0] if "/" in result.branch_name else "?",
                result.branch_name, result.files_changed, result.duration_seconds,
                result.pr_url or "(none)", result.error_message or "(none)",
            )
            results.append(result)
            run_id = await _record_run(
                config.name, result,
                project=config.project, repo=config.repo,
            )
            # For interactive sessions, update the channel_id on the run
            if interactive and result.status == "waiting_for_reply":
                await _update_session_channel(
                    run_id, interactive_channel_id or config.target_channel,
                )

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
    interactive: bool = False,
    interactive_channel_id: str = "",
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
    notify_channel = interactive_channel_id or config.target_channel
    msg_ts = ""
    if slack_client and notify_channel:
        try:
            mode_label = " (interactive)" if interactive else ""
            resp = slack_client.chat_postMessage(
                channel=notify_channel,
                text=f":robot_face: Starting work on *#{wi_id}: {title}*{mode_label}\nRepo: {config.project}/{repo}",
            )
            msg_ts = resp.get("ts", "") if resp else ""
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

    if interactive:
        # Interactive mode: hold semaphore only during Claude Code execution
        async with sem:
            try:
                result = await _run_coding_iterative(
                    config, repo, wi_id, title, description, branch,
                    devops_client, devops_config,
                    slack_client=slack_client,
                    channel_id=notify_channel,
                    thread_ts=msg_ts,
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
    else:
        # Fire-and-forget: hold semaphore for the entire run
        async with sem:
            try:
                result = await _run_coding_oneshot(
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

    # Notify Slack with result (skip for waiting_for_reply — handled inside iterative)
    if result.status != "waiting_for_reply" and slack_client and config.target_channel:
        _notify_result(slack_client, config, result)

    return result


async def _run_coding_oneshot(
    config: CodingTaskConfig,
    repo: str,
    wi_id: int,
    title: str,
    description: str,
    branch: str,
    devops_client,
    devops_config,
) -> PipelineResult:
    """Multi-agent coding pipeline: plan -> execute -> review -> sign-off -> PR.

    Phase 1 — Project Leader creates an implementation plan and selects a specialist.
    Phase 2 — Selected specialist implements the plan.
    Phase 3 — QA reviews the changes and fixes minor issues.
    Phase 4 — Project Leader signs off on the final result.
    """
    creds = await _build_git_credentials(devops_config)

    # Step 1: Clone/fetch repo
    logger.info("WI #%d [step 1/10]: cloning/fetching repo %s/%s", wi_id, config.project, repo)
    repo_dir = await ensure_repo_cloned(config.project, repo, creds)

    # Step 2: Detect the remote default branch
    logger.info("WI #%d [step 2/10]: detecting default branch", wi_id)
    default_branch = await get_default_branch(repo_dir)
    logger.info("WI #%d: default branch = '%s'", wi_id, default_branch)

    # Step 3: Create worktree
    logger.info("WI #%d [step 3/10]: creating worktree for branch '%s' from origin/%s", wi_id, branch, default_branch)
    worktree_dir = await create_worktree(repo_dir, branch, f"origin/{default_branch}")

    try:
        # Copy agent definitions into the worktree so Claude Code can find them
        copy_agents_to_worktree(worktree_dir)

        # Pre-fetch KB context
        kb_context = await _fetch_kb_context(title, description)

        # ── Phase 1: Project Leader — Planning ──────────────────────────
        logger.info("WI #%d [step 4/10]: Phase 1 — Project Leader planning", wi_id)
        plan_prompt = build_planning_prompt(wi_id, title, description, kb_context=kb_context)
        plan_result: CodingResult = await run_claude_code(
            worktree_dir, plan_prompt,
            agent="project-leader", max_turns=25,
        )

        if not plan_result.success:
            logger.warning("WI #%d: Planning phase failed: %s", wi_id, plan_result.stderr[:500])
            return PipelineResult(
                status="error", work_item_id=wi_id, work_item_title=title,
                branch_name=branch, claude_output=plan_result.result_text[:2000],
                error_message=f"Planning failed: {plan_result.stderr[:500] or f'Exit {plan_result.exit_code}'}",
            )

        plan = parse_plan_output(plan_result.result_text)
        logger.info(
            "WI #%d: Plan ready — specialist=%s, confidence=%s, steps=%d",
            wi_id, plan.specialist, plan.confidence, len(plan.steps),
        )

        # ── Phase 2: Specialist — Execution ─────────────────────────────
        logger.info("WI #%d [step 5/10]: Phase 2 — %s executing", wi_id, plan.specialist)
        exec_prompt = build_execution_prompt(wi_id, title, description, plan)
        exec_result: CodingResult = await run_claude_code(
            worktree_dir, exec_prompt,
            agent=plan.specialist, max_turns=50,
        )

        if not exec_result.success:
            logger.warning("WI #%d: Execution phase failed: %s", wi_id, exec_result.stderr[:500])
            return PipelineResult(
                status="error", work_item_id=wi_id, work_item_title=title,
                branch_name=branch, claude_output=exec_result.result_text[:2000],
                error_message=f"Execution failed ({plan.specialist}): {exec_result.stderr[:500] or f'Exit {exec_result.exit_code}'}",
            )

        logger.info("WI #%d: Execution complete (duration=%ds)", wi_id, exec_result.duration_seconds)

        # ── Phase 3: QA — Review ────────────────────────────────────────
        logger.info("WI #%d [step 6/10]: Phase 3 — Quality Assurance review", wi_id)
        review_prompt = build_review_prompt(wi_id, title, plan)
        review_result: CodingResult = await run_claude_code(
            worktree_dir, review_prompt,
            agent="quality-assurance", max_turns=25,
        )

        review = ReviewResult()
        if review_result.success:
            review = parse_review_output(review_result.result_text)
            logger.info(
                "WI #%d: QA review — approved=%s, score=%d/10, fixes=%d",
                wi_id, review.approved, review.quality_score, len(review.fixes_applied),
            )
        else:
            logger.warning("WI #%d: QA review phase failed (continuing): %s", wi_id, review_result.stderr[:300])
            review = ReviewResult(approved=True, summary="QA phase failed, proceeding with sign-off")

        # ── Phase 4: Project Leader — Sign-off ──────────────────────────
        logger.info("WI #%d [step 7/10]: Phase 4 — Project Leader sign-off", wi_id)
        signoff_prompt = build_signoff_prompt(wi_id, title, plan, review)
        signoff_result: CodingResult = await run_claude_code(
            worktree_dir, signoff_prompt,
            agent="project-leader", max_turns=20,
        )

        signoff = SignOffResult(approved=True)
        if signoff_result.success:
            signoff = parse_signoff_output(signoff_result.result_text)
            logger.info("WI #%d: Sign-off — approved=%s, summary=%s", wi_id, signoff.approved, signoff.summary[:100])
        else:
            logger.warning("WI #%d: Sign-off phase failed (continuing): %s", wi_id, signoff_result.stderr[:300])

        if not signoff.approved:
            logger.warning("WI #%d: Project Leader did NOT approve. Issues: %s", wi_id, signoff.issues)

        # Clean up agent files before committing so they don't end up in the PR
        cleanup_agents_from_worktree(worktree_dir)

        # ── Step 8: Commit and push ─────────────────────────────────────
        logger.info("WI #%d [step 8/10]: committing and pushing to branch '%s'", wi_id, branch)
        files_changed = await commit_and_push(
            worktree_dir, branch,
            f"autocode: {title} (#{wi_id})",
            creds, config.project, repo,
        )

        if files_changed == 0:
            logger.info("WI #%d: no file changes after multi-agent pipeline", wi_id)
            return PipelineResult(
                status="no_changes", work_item_id=wi_id, work_item_title=title,
                branch_name=branch, claude_output=plan.plan_summary,
            )

        logger.info("WI #%d: pushed %d file(s) to branch '%s'", wi_id, files_changed, branch)

        # ── Step 9: Create draft PR ─────────────────────────────────────
        logger.info("WI #%d [step 9/10]: creating draft PR '%s' -> '%s'", wi_id, branch, default_branch)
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
            pr_description = build_pr_description_with_agents(
                wi_id, title, description, files_changed, plan, review, signoff,
            )
            pr_data = await devops_client.create_pull_request(
                project=config.project,
                repo_id=repo_id,
                source_branch=branch,
                target_branch=default_branch,
                title=f"autocode: {title} (#{wi_id})",
                description=pr_description,
                work_item_ids=[wi_id],
                is_draft=True,
            )
            pr_id = pr_data.get("pullRequestId", "")
            web_url = pr_data.get("url", "")
            if web_url and "/_apis/" in web_url:
                base = web_url.split("/_apis/")[0]
                pr_url = f"{base}/{quote(config.project)}/_git/{quote(repo)}/pullrequest/{pr_id}"
            else:
                pr_url = web_url

            logger.info("WI #%d: draft PR created — id=%s, url=%s", wi_id, pr_id, pr_url)

            # ── Step 10: Update work item ───────────────────────────────
            done_state = settings.coding_wi_done_state
            logger.info("WI #%d [step 10/10]: commenting PR link and setting state -> '%s'", wi_id, done_state)
            try:
                await devops_client.update_work_item(
                    config.project, wi_id,
                    fields={"System.State": done_state},
                    comment=f"Draft PR created: {pr_url}",
                )
                logger.info("WI #%d: state -> '%s'", wi_id, done_state)
            except Exception:
                logger.warning("Could not update work item #%d state/comment", wi_id, exc_info=True)

        total_cost = (
            plan_result.cost_usd + exec_result.cost_usd
            + review_result.cost_usd + signoff_result.cost_usd
        )
        logger.info(
            "WI #%d: multi-agent pipeline complete — "
            "specialist=%s, qa_score=%d, approved=%s, files=%d, cost=$%.4f",
            wi_id, plan.specialist, review.quality_score,
            signoff.approved, files_changed, total_cost,
        )

        return PipelineResult(
            status="success",
            work_item_id=wi_id,
            work_item_title=title,
            branch_name=branch,
            pr_url=pr_url,
            files_changed=files_changed,
            claude_output=plan.plan_summary,
        )

    finally:
        cleanup_agents_from_worktree(worktree_dir)
        await cleanup_worktree(repo_dir, branch)


def _build_prompt(
    wi_id: int, title: str, description: str, kb_context: str = "",
) -> str:
    parts = [
        f"Implement the following Azure DevOps work item #{wi_id}.",
        f"\nTitle: {title}",
    ]
    if description:
        parts.append(f"\nDescription:\n{description}")
    if kb_context:
        from src.llm.prompts import CODING_KB_CONTEXT_TEMPLATE
        parts.append(CODING_KB_CONTEXT_TEMPLATE.format(kb_context=kb_context))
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


def _notify_result(
    slack_client, config: CodingTaskConfig, result: PipelineResult,
    channel_override: str = "", thread_ts: str = "",
) -> str:
    """Post result notification to Slack. Returns message timestamp."""
    try:
        if result.status == "success":
            text = (
                f":white_check_mark: *Coding complete: #{result.work_item_id} {result.work_item_title}*\n"
                f"Branch: `{result.branch_name}` | Files: {result.files_changed} | "
                f"Duration: {result.duration_seconds}s\n"
                f"Pipeline: Project Leader -> Specialist -> QA -> Sign-off"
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

        channel = channel_override or config.target_channel
        kwargs = {"channel": channel, "text": text}
        if thread_ts:
            kwargs["thread_ts"] = thread_ts
        resp = slack_client.chat_postMessage(**kwargs)
        return resp.get("ts", "") if resp else ""
    except Exception:
        logger.debug("Failed to notify Slack about coding result")
        return ""


async def _record_run(
    task_name: str, result: PipelineResult,
    project: str = "", repo: str = "",
) -> uuid.UUID:
    """Record coding run and clean up old history. Returns the run ID."""
    run_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    async with async_session() as session:
        cutoff = now - timedelta(days=_HISTORY_RETENTION_DAYS)
        await session.execute(
            delete(CodingRun).where(
                CodingRun.task_name == task_name,
                CodingRun.ran_at < cutoff,
            )
        )

        session.add(CodingRun(
            id=run_id,
            task_name=task_name,
            work_item_id=result.work_item_id,
            work_item_title=result.work_item_title,
            ran_at=now,
            status=result.status,
            branch_name=result.branch_name,
            pr_url=result.pr_url,
            files_changed=result.files_changed,
            duration_seconds=result.duration_seconds,
            claude_output=result.claude_output[:5000] if result.claude_output else None,
            error_message=result.error_message,
            # Interactive session fields
            session_id=result.session_id or None,
            conversation_state=(
                "waiting_for_reply" if result.status == "waiting_for_reply"
                else "complete" if result.status in ("success", "no_changes")
                else None
            ),
            slack_channel_id=None,
            slack_thread_ts=result.slack_thread_ts or None,
            worktree_path=result.worktree_path or None,
            iteration_count=0,
            last_activity_at=now,
            project=project or None,
            repo=repo or None,
        ))
        await session.commit()

    return run_id


async def _update_session_channel(run_id: uuid.UUID, channel_id: str) -> None:
    """Update the slack_channel_id on a CodingRun after recording."""
    async with async_session() as session:
        stmt = select(CodingRun).where(CodingRun.id == run_id)
        result = await session.execute(stmt)
        db_run = result.scalars().first()
        if db_run:
            db_run.slack_channel_id = channel_id
            await session.commit()


# ── Interactive session functions ─────────────────────────────────────


async def _fetch_kb_context(title: str, description: str) -> str:
    """Pre-fetch relevant KB context for the coding prompt."""
    if not settings.coding_kb_context_enabled:
        return ""
    try:
        from src.graph.client import search
        query = f"{title} {description}"[:300]
        results = await search(query, num_results=5, group_ids=["global"])
        if not results:
            return ""
        lines = []
        for r in results:
            fact = r.get("fact", "")
            if fact:
                lines.append(f"- {fact}")
        return "\n".join(lines) if lines else ""
    except Exception:
        logger.debug("Could not fetch KB context for coding prompt", exc_info=True)
        return ""


async def _run_coding_iterative(
    config: CodingTaskConfig,
    repo: str,
    wi_id: int,
    title: str,
    description: str,
    branch: str,
    devops_client,
    devops_config,
    slack_client=None,
    channel_id: str = "",
    thread_ts: str = "",
) -> PipelineResult:
    """Interactive multi-agent coding: plan -> execute -> classify -> possibly wait -> review."""
    from src.coding.classifier import classify_output

    creds = await _build_git_credentials(devops_config)

    # Step 1-3: Clone, detect branch, create worktree
    repo_dir = await ensure_repo_cloned(config.project, repo, creds)
    default_branch = await get_default_branch(repo_dir)
    worktree_dir = await create_worktree(repo_dir, branch, f"origin/{default_branch}")

    # Copy agent definitions into worktree
    copy_agents_to_worktree(worktree_dir)

    # Step 4: Pre-fetch KB context
    kb_context = await _fetch_kb_context(title, description)

    # ── Phase 1: Project Leader — Planning ──────────────────────────
    logger.info("WI #%d [interactive]: Phase 1 — Project Leader planning", wi_id)
    plan_prompt = build_planning_prompt(wi_id, title, description, kb_context=kb_context)
    plan_result: CodingResult = await run_claude_code(
        worktree_dir, plan_prompt,
        agent="project-leader", max_turns=25,
    )

    if not plan_result.success:
        cleanup_agents_from_worktree(worktree_dir)
        await cleanup_worktree(repo_dir, branch)
        return PipelineResult(
            status="error", work_item_id=wi_id, work_item_title=title,
            branch_name=branch, claude_output=plan_result.result_text[:2000],
            error_message=f"Planning failed: {plan_result.stderr[:500] or f'Exit {plan_result.exit_code}'}",
        )

    plan = parse_plan_output(plan_result.result_text)
    logger.info("WI #%d [interactive]: Plan ready — specialist=%s", wi_id, plan.specialist)

    # Notify Slack about the plan
    if slack_client and channel_id:
        try:
            plan_text = f":clipboard: *Plan for #{wi_id}: {title}*\nSpecialist: `{plan.specialist}`\n"
            if plan.steps:
                plan_text += "\n".join(f"  {i}. {s}" for i, s in enumerate(plan.steps, 1))
            slack_client.chat_postMessage(
                channel=channel_id, text=plan_text, thread_ts=thread_ts or None,
            )
        except Exception:
            logger.debug("Failed to post plan to Slack thread")

    # ── Phase 2: Specialist — Execution ─────────────────────────────
    logger.info("WI #%d [interactive]: Phase 2 — %s executing", wi_id, plan.specialist)
    exec_prompt = build_execution_prompt(wi_id, title, description, plan)
    coding_result: CodingResult = await run_claude_code(
        worktree_dir, exec_prompt,
        agent=plan.specialist, max_turns=50,
    )

    if not coding_result.success:
        cleanup_agents_from_worktree(worktree_dir)
        await cleanup_worktree(repo_dir, branch)
        return PipelineResult(
            status="error", work_item_id=wi_id, work_item_title=title,
            branch_name=branch, claude_output=coding_result.result_text[:2000],
            error_message=f"Execution failed ({plan.specialist}): {coding_result.stderr[:500] or f'Exit {coding_result.exit_code}'}",
        )

    # Classify output — specialist may have questions
    classification = await classify_output(coding_result.stdout)

    if classification.action == "has_questions":
        questions_text = "\n".join(f"  - {q}" for q in classification.questions) if classification.questions else ""
        msg = (
            f":thinking_face: *{plan.specialist} has questions about #{wi_id}: {title}*\n"
            f"{classification.summary}\n"
        )
        if questions_text:
            msg += f"\n{questions_text}\n"
        msg += "\n_Reply in this thread to continue. Say \"create PR\" when done, or \"cancel\" to abort._"

        reply_ts = ""
        if slack_client and channel_id:
            try:
                resp = slack_client.chat_postMessage(
                    channel=channel_id, text=msg, thread_ts=thread_ts or None,
                )
                reply_ts = resp.get("ts", "") if resp else ""
            except Exception:
                logger.debug("Failed to post questions to Slack thread")

        return PipelineResult(
            status="waiting_for_reply",
            work_item_id=wi_id,
            work_item_title=title,
            branch_name=branch,
            claude_output=coding_result.stdout[:2000],
            session_id=coding_result.session_id,
            worktree_path=worktree_dir,
            slack_thread_ts=thread_ts or reply_ts,
        )

    # ── Phase 3 & 4: QA Review + Project Leader Sign-off ────────────
    logger.info("WI #%d [interactive]: Phase 3 — QA review", wi_id)
    review_prompt = build_review_prompt(wi_id, title, plan)
    review_result: CodingResult = await run_claude_code(
        worktree_dir, review_prompt,
        agent="quality-assurance", max_turns=25,
    )
    review = ReviewResult()
    if review_result.success:
        review = parse_review_output(review_result.result_text)

    logger.info("WI #%d [interactive]: Phase 4 — Project Leader sign-off", wi_id)
    signoff_prompt = build_signoff_prompt(wi_id, title, plan, review)
    signoff_result: CodingResult = await run_claude_code(
        worktree_dir, signoff_prompt,
        agent="project-leader", max_turns=20,
    )
    signoff = SignOffResult(approved=True)
    if signoff_result.success:
        signoff = parse_signoff_output(signoff_result.result_text)

    # Clean up agents before finalizing
    cleanup_agents_from_worktree(worktree_dir)

    # Complete — commit, PR, cleanup
    return await _finalize_and_pr(
        config, repo, wi_id, title, description, branch,
        worktree_dir, coding_result, creds, devops_client, devops_config,
        plan=plan, review=review, signoff=signoff,
    )


async def _finalize_and_pr(
    config: CodingTaskConfig,
    repo: str,
    wi_id: int,
    title: str,
    description: str,
    branch: str,
    worktree_dir: str,
    coding_result: CodingResult,
    creds: GitCredentials,
    devops_client,
    devops_config,
    plan: PlanResult | None = None,
    review: ReviewResult | None = None,
    signoff: SignOffResult | None = None,
) -> PipelineResult:
    """Commit, push, create draft PR, update WI, cleanup worktree."""
    repo_dir = worktree_dir.rsplit("/.worktrees/", 1)[0] if "/.worktrees/" in worktree_dir.replace("\\", "/") else worktree_dir
    default_branch = await get_default_branch(repo_dir)

    try:
        # Clean up agent files before commit so they don't end up in the PR
        cleanup_agents_from_worktree(worktree_dir)

        files_changed = await commit_and_push(
            worktree_dir, branch,
            f"autocode: {title} (#{wi_id})",
            creds, config.project, repo,
        )

        if files_changed == 0:
            return PipelineResult(
                status="no_changes",
                work_item_id=wi_id,
                work_item_title=title,
                branch_name=branch,
                claude_output=coding_result.stdout[:2000] if coding_result else "",
            )

        # Create draft PR — use agent-enhanced description if available
        repos = await devops_client.list_repositories(config.project)
        repo_id = None
        for r in repos:
            if r.get("name", "").lower() == repo.lower():
                repo_id = r.get("id")
                break

        pr_url = ""
        if repo_id:
            if plan and review and signoff:
                pr_desc = build_pr_description_with_agents(
                    wi_id, title, description, files_changed, plan, review, signoff,
                )
            else:
                pr_desc = _build_pr_description(wi_id, title, description, files_changed)

            pr_data = await devops_client.create_pull_request(
                project=config.project,
                repo_id=repo_id,
                source_branch=branch,
                target_branch=default_branch,
                title=f"autocode: {title} (#{wi_id})",
                description=pr_desc,
                work_item_ids=[wi_id],
                is_draft=True,
            )
            pr_id = pr_data.get("pullRequestId", "")
            web_url = pr_data.get("url", "")
            if web_url and "/_apis/" in web_url:
                base = web_url.split("/_apis/")[0]
                pr_url = f"{base}/{quote(config.project)}/_git/{quote(repo)}/pullrequest/{pr_id}"
            else:
                pr_url = web_url

            done_state = settings.coding_wi_done_state
            try:
                await devops_client.update_work_item(
                    config.project, wi_id,
                    fields={"System.State": done_state},
                    comment=f"Draft PR created: {pr_url}",
                )
            except Exception:
                logger.warning("Could not update work item #%d state/comment", wi_id, exc_info=True)

        return PipelineResult(
            status="success",
            work_item_id=wi_id,
            work_item_title=title,
            branch_name=branch,
            pr_url=pr_url,
            files_changed=files_changed,
            claude_output=coding_result.stdout[:2000] if coding_result else "",
        )
    finally:
        await cleanup_worktree(repo_dir, branch)


async def resume_coding_session(
    channel_id: str, thread_ts: str, user_reply: str,
) -> PipelineResult:
    """Resume an interactive coding session from a Slack thread reply."""
    from src.coding.classifier import classify_output

    # Load session from DB
    async with async_session() as session:
        stmt = (
            select(CodingRun)
            .where(
                CodingRun.slack_channel_id == channel_id,
                CodingRun.slack_thread_ts == thread_ts,
                CodingRun.conversation_state == "waiting_for_reply",
            )
        )
        result = await session.execute(stmt)
        run = result.scalars().first()

    if not run:
        return PipelineResult(
            status="error", error_message="No active coding session found for this thread.",
        )

    if not run.session_id or not run.worktree_path:
        return PipelineResult(
            status="error", error_message="Session missing session_id or worktree path.",
        )

    # Optionally fetch KB context based on the reply
    kb_context = ""
    if settings.coding_kb_context_enabled and len(user_reply) > 20:
        kb_context = await _fetch_kb_context(user_reply, "")

    # Build resume prompt
    prompt = user_reply
    if kb_context:
        prompt += f"\n\nAdditional context from team knowledge base:\n{kb_context}"

    # Re-acquire semaphore for Claude Code execution
    sem = _get_semaphore()
    async with sem:
        coding_result = await resume_claude_code(
            run.worktree_path, run.session_id, prompt,
        )

    if not coding_result.success:
        return PipelineResult(
            status="error",
            work_item_id=run.work_item_id,
            work_item_title=run.work_item_title or "",
            branch_name=run.branch_name or "",
            claude_output=coding_result.stdout[:2000],
            error_message=coding_result.stderr[:500] or f"Exit code {coding_result.exit_code}",
        )

    # Classify output
    classification = await classify_output(coding_result.stdout)

    now = datetime.now(timezone.utc)
    new_session_id = coding_result.session_id or run.session_id

    if classification.action == "has_questions":
        # Update DB — still waiting
        async with async_session() as session:
            stmt = select(CodingRun).where(CodingRun.id == run.id)
            result = await session.execute(stmt)
            db_run = result.scalars().first()
            if db_run:
                db_run.session_id = new_session_id
                db_run.iteration_count = (db_run.iteration_count or 0) + 1
                db_run.last_activity_at = now
                db_run.claude_output = coding_result.stdout[:5000]
                await session.commit()

        questions_text = "\n".join(f"  - {q}" for q in classification.questions) if classification.questions else ""
        summary = classification.summary
        if questions_text:
            summary += f"\n{questions_text}"

        return PipelineResult(
            status="waiting_for_reply",
            work_item_id=run.work_item_id,
            work_item_title=run.work_item_title or "",
            branch_name=run.branch_name or "",
            claude_output=summary,
            session_id=new_session_id,
            worktree_path=run.worktree_path,
            slack_thread_ts=thread_ts,
        )

    # Complete — update DB and finalize
    async with async_session() as session:
        stmt = select(CodingRun).where(CodingRun.id == run.id)
        result = await session.execute(stmt)
        db_run = result.scalars().first()
        if db_run:
            db_run.session_id = new_session_id
            db_run.conversation_state = "complete"
            db_run.iteration_count = (db_run.iteration_count or 0) + 1
            db_run.last_activity_at = now
            db_run.claude_output = coding_result.stdout[:5000]
            await session.commit()

    return PipelineResult(
        status="complete_pending_pr",
        work_item_id=run.work_item_id,
        work_item_title=run.work_item_title or "",
        branch_name=run.branch_name or "",
        claude_output=coding_result.stdout[:2000],
        session_id=new_session_id,
        worktree_path=run.worktree_path,
    )


async def finalize_coding_session(channel_id: str, thread_ts: str) -> PipelineResult:
    """Finalize an interactive session: commit, push, create PR."""
    from src.coding.git_ops import _repo_dir

    async with async_session() as session:
        stmt = (
            select(CodingRun)
            .where(
                CodingRun.slack_channel_id == channel_id,
                CodingRun.slack_thread_ts == thread_ts,
                CodingRun.conversation_state.in_(["waiting_for_reply", "in_progress"]),
            )
        )
        result = await session.execute(stmt)
        run = result.scalars().first()

    if not run:
        return PipelineResult(
            status="error", error_message="No active coding session found for this thread.",
        )

    if not run.worktree_path or not run.project or not run.repo:
        return PipelineResult(
            status="error", error_message="Session missing worktree/project/repo info.",
        )

    from src.devops import get_config as get_devops_config
    from src.devops.client import DevOpsClient

    devops_config = get_devops_config()
    if not devops_config:
        return PipelineResult(status="error", error_message="Azure DevOps not configured.")

    client = DevOpsClient(devops_config)
    await client.authenticate()

    try:
        creds = await _build_git_credentials(devops_config)

        # Use a dummy CodingResult — the work was already done by Claude Code
        dummy_result = CodingResult(success=True, exit_code=0)

        from src.coding.config import load_coding_task
        config = await load_coding_task(run.task_name)
        if not config:
            # Build a minimal config for finalization
            config = CodingTaskConfig(
                name=run.task_name, project=run.project, repo=run.repo,
                tag="", schedule_raw="", schedule_type="", schedule_params={},
                target_channel=channel_id,
            )

        pr_result = await _finalize_and_pr(
            config, run.repo, run.work_item_id,
            run.work_item_title or "", "",
            run.branch_name or "",
            run.worktree_path, dummy_result, creds, client, devops_config,
        )

        # Update DB
        now = datetime.now(timezone.utc)
        async with async_session() as session:
            stmt = select(CodingRun).where(CodingRun.id == run.id)
            result = await session.execute(stmt)
            db_run = result.scalars().first()
            if db_run:
                db_run.conversation_state = "complete"
                db_run.status = pr_result.status
                db_run.pr_url = pr_result.pr_url
                db_run.files_changed = pr_result.files_changed
                db_run.last_activity_at = now
                await session.commit()

        return pr_result

    finally:
        await client.close()


async def cancel_coding_session(channel_id: str, thread_ts: str) -> PipelineResult:
    """Cancel an interactive session: cleanup worktree, reset WI state."""
    async with async_session() as session:
        stmt = (
            select(CodingRun)
            .where(
                CodingRun.slack_channel_id == channel_id,
                CodingRun.slack_thread_ts == thread_ts,
                CodingRun.conversation_state.in_(["waiting_for_reply", "in_progress"]),
            )
        )
        result = await session.execute(stmt)
        run = result.scalars().first()

    if not run:
        return PipelineResult(
            status="error", error_message="No active coding session found for this thread.",
        )

    # Cleanup worktree
    if run.worktree_path and run.branch_name:
        try:
            worktree_dir = run.worktree_path
            repo_dir = worktree_dir.rsplit("/.worktrees/", 1)[0] if "/.worktrees/" in worktree_dir.replace("\\", "/") else worktree_dir
            await cleanup_worktree(repo_dir, run.branch_name)
        except Exception:
            logger.warning("Failed to cleanup worktree for cancelled session", exc_info=True)

    # Reset WI state to pickup state
    try:
        from src.devops import get_config as get_devops_config
        from src.devops.client import DevOpsClient

        devops_config = get_devops_config()
        if devops_config and run.project:
            client = DevOpsClient(devops_config)
            await client.authenticate()
            try:
                pickup_state = settings.coding_wi_pickup_states.split(",")[0].strip()
                await client.update_work_item(
                    run.project, run.work_item_id,
                    fields={"System.State": pickup_state},
                    comment="Coding session cancelled.",
                )
            finally:
                await client.close()
    except Exception:
        logger.warning("Could not reset WI #%d state after cancellation", run.work_item_id, exc_info=True)

    # Update DB
    now = datetime.now(timezone.utc)
    async with async_session() as session:
        stmt = select(CodingRun).where(CodingRun.id == run.id)
        result = await session.execute(stmt)
        db_run = result.scalars().first()
        if db_run:
            db_run.conversation_state = "cancelled"
            db_run.status = "cancelled"
            db_run.last_activity_at = now
            await session.commit()

    return PipelineResult(
        status="cancelled",
        work_item_id=run.work_item_id,
        work_item_title=run.work_item_title or "",
        branch_name=run.branch_name or "",
    )


async def get_active_session(channel_id: str, thread_ts: str) -> CodingRun | None:
    """Look up an active coding session by Slack thread."""
    async with async_session() as session:
        stmt = (
            select(CodingRun)
            .where(
                CodingRun.slack_channel_id == channel_id,
                CodingRun.slack_thread_ts == thread_ts,
                CodingRun.conversation_state == "waiting_for_reply",
            )
        )
        result = await session.execute(stmt)
        return result.scalars().first()


async def get_active_sessions() -> list[CodingRun]:
    """List all active interactive sessions."""
    async with async_session() as session:
        stmt = (
            select(CodingRun)
            .where(CodingRun.conversation_state.in_(["waiting_for_reply", "in_progress"]))
            .order_by(CodingRun.last_activity_at.desc())
            .limit(20)
        )
        result = await session.execute(stmt)
        return list(result.scalars().all())
