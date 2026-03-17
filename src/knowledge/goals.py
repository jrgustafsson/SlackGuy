"""Goal/Epic progress tracking from Azure DevOps."""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from src.devops.client import DevOpsClient
from src.devops.config import DevOpsConfig

logger = logging.getLogger(__name__)

DONE_STATES = {"closed", "done", "resolved"}
IN_PROGRESS_STATES = {"active", "in progress", "committed"}
MAX_PARENT_LEVELS = 5


@dataclass
class EpicProgress:
    epic_id: int
    title: str
    state: str
    project: str
    project_display: str
    total_items: int
    done_items: int
    in_progress_items: int
    new_items: int
    epic_url: str = ""
    remaining: list[dict] = field(default_factory=list)
    linked_prs: list[dict] = field(default_factory=list)


def _work_item_url(item: dict) -> str:
    """Build a web URL for a work item from its API URL."""
    api_url = item.get("url", "")
    if api_url and "/_apis/wit/workItems/" in api_url:
        return api_url.split("/_apis/wit/workItems/")[0] + f"/_workitems/edit/{item.get('id', '')}"
    return ""


def _get_field(item: dict, name: str, default=""):
    return item.get("fields", {}).get(name, default)


def _get_assignee(item: dict) -> str:
    assigned = _get_field(item, "System.AssignedTo")
    if isinstance(assigned, dict):
        return assigned.get("displayName", "unassigned")
    return assigned or "unassigned"


async def get_epic_progress(
    project: str,
    client: DevOpsClient,
    config: DevOpsConfig,
    iteration: str | None = None,
) -> list[EpicProgress]:
    """Find Epics relevant to the current sprint and compute progress."""

    # Step 1: Get all sprint items
    sprint_items = await client.get_all_sprint_items(project, iteration)
    if not sprint_items:
        logger.info("Goal progress for %s: no sprint items found", project)
        return []

    items_by_id: dict[int, dict] = {item["id"]: item for item in sprint_items}
    sprint_item_ids = set(items_by_id.keys())
    logger.info(
        "Goal progress for %s: %d sprint items, types: %s",
        project, len(sprint_items),
        ", ".join(sorted({_get_field(i, "System.WorkItemType") for i in sprint_items})),
    )

    # Step 2: Walk up parent chain to find Epics
    items_needing_parents = list(sprint_items)

    for _ in range(MAX_PARENT_LEVELS):
        parent_ids_to_fetch = set()
        for item in items_needing_parents:
            parent_id = _get_field(item, "System.Parent")
            if parent_id and int(parent_id) not in items_by_id:
                parent_ids_to_fetch.add(int(parent_id))

        if not parent_ids_to_fetch:
            break

        parents = await client.get_work_items_by_ids(project, list(parent_ids_to_fetch))
        for p in parents:
            items_by_id[p["id"]] = p

        # Next iteration: walk up from these parents
        items_needing_parents = parents

    # Step 3: For each sprint item, find its ancestor Epic
    def _find_epic_ancestor(item_id: int) -> int | None:
        visited = set()
        current = item_id
        while current and current not in visited:
            visited.add(current)
            item = items_by_id.get(current)
            if not item:
                return None
            if _get_field(item, "System.WorkItemType") == "Epic":
                return current
            parent = _get_field(item, "System.Parent")
            if not parent:
                return None
            current = int(parent)
        return None

    epics_children: dict[int, list[int]] = {}  # epic_id -> [sprint_item_ids]
    for sid in sprint_item_ids:
        item = items_by_id[sid]
        # Skip Epics themselves from being counted as children
        if _get_field(item, "System.WorkItemType") == "Epic":
            epic_id = sid
        else:
            epic_id = _find_epic_ancestor(sid)
        if epic_id is not None:
            epics_children.setdefault(epic_id, [])
            if sid != epic_id:
                epics_children[epic_id].append(sid)

    if not epics_children:
        logger.info("Goal progress for %s: no Epics found in parent chain of %d sprint items", project, len(sprint_items))
        return []

    logger.info("Goal progress for %s: %d Epic(s) found", project, len(epics_children))

    # Step 4: Find linked PRs (completed in last 7 days)
    pr_to_work_items: dict[int, set[int]] = {}
    pr_details: dict[int, dict] = {}
    one_week_ago = datetime.now(timezone.utc) - timedelta(days=7)

    try:
        completed_prs = await client.get_completed_pull_requests(project, top=20)
        recent_prs = [
            pr for pr in completed_prs
            if pr.get("closedDate", "") >= one_week_ago.strftime("%Y-%m-%dT%H:%M:%S")
        ]

        for pr in recent_prs:
            pr_id = pr.get("pullRequestId")
            repo_id = pr.get("repository", {}).get("id", "")
            if not pr_id or not repo_id:
                continue
            try:
                refs = await client.get_pr_work_item_refs(project, repo_id, pr_id)
                wi_ids = set()
                for ref in refs:
                    wi_url = ref.get("url", "")
                    # URL ends with /workItems/{id}
                    try:
                        wi_id = int(wi_url.rstrip("/").split("/")[-1])
                        wi_ids.add(wi_id)
                    except (ValueError, IndexError):
                        pass
                if wi_ids:
                    pr_to_work_items[pr_id] = wi_ids
                    repo_web = pr.get("repository", {}).get("webUrl", "")
                    pr_details[pr_id] = {
                        "id": pr_id,
                        "title": pr.get("title", "Untitled"),
                        "author": pr.get("createdBy", {}).get("displayName", "?"),
                        "url": f"{repo_web}/pullrequest/{pr_id}" if repo_web else "",
                    }
            except Exception:
                logger.debug("Could not fetch work items for PR %s", pr_id)
    except Exception:
        logger.warning("Could not fetch completed PRs for goal progress", exc_info=True)

    # Step 5: Build EpicProgress for each Epic
    display = config.display_name(project)
    result = []

    for epic_id, children_ids in epics_children.items():
        epic_item = items_by_id.get(epic_id)
        if not epic_item:
            continue

        total = len(children_ids)
        if total == 0:
            continue

        done = 0
        in_progress = 0
        new_count = 0
        remaining = []

        for cid in children_ids:
            child = items_by_id.get(cid)
            if not child:
                continue
            state = _get_field(child, "System.State", "").lower()
            if state in DONE_STATES:
                done += 1
            elif state in IN_PROGRESS_STATES:
                in_progress += 1
                remaining.append({
                    "id": cid,
                    "title": _get_field(child, "System.Title"),
                    "state": _get_field(child, "System.State"),
                    "assignee": _get_assignee(child),
                    "url": _work_item_url(child),
                })
            else:
                new_count += 1
                remaining.append({
                    "id": cid,
                    "title": _get_field(child, "System.Title"),
                    "state": _get_field(child, "System.State"),
                    "assignee": _get_assignee(child),
                    "url": _work_item_url(child),
                })

        # Match PRs to this Epic's children
        all_children = set(children_ids)
        linked = []
        for pr_id, wi_ids in pr_to_work_items.items():
            if wi_ids & all_children:
                linked.append(pr_details[pr_id])

        result.append(EpicProgress(
            epic_id=epic_id,
            title=_get_field(epic_item, "System.Title"),
            state=_get_field(epic_item, "System.State"),
            project=project,
            project_display=display,
            total_items=total,
            done_items=done,
            in_progress_items=in_progress,
            new_items=new_count,
            epic_url=_work_item_url(epic_item),
            remaining=remaining,
            linked_prs=linked,
        ))

    # Sort by completion percentage ascending (least complete first)
    result.sort(key=lambda e: e.done_items / max(e.total_items, 1))
    return result


async def generate_goal_report(
    project_filter: str | None = None,
    iteration: str | None = None,
) -> list[EpicProgress] | None:
    """Generate goal progress data for all (or filtered) projects.

    Returns list of EpicProgress or None if DevOps not configured / no Epics found.
    """
    from src.devops import get_config

    config = get_config()
    if not config:
        return None

    if project_filter:
        resolved = config.resolve_project(project_filter)
        if not resolved:
            return None
        projects = [resolved]
    else:
        projects = config.projects

    client = DevOpsClient(config)
    try:
        await client.authenticate()
        all_epics = []
        for project in projects:
            try:
                epics = await get_epic_progress(project, client, config, iteration)
                all_epics.extend(epics)
            except Exception:
                logger.warning("Could not fetch goal progress for %s", project, exc_info=True)
        return all_epics if all_epics else None
    finally:
        await client.close()
