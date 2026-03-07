"""Pre-built DevOps queries — translate natural language intents to API calls."""

import logging
import re

from src.devops.client import DevOpsClient
from src.devops.config import DevOpsConfig

logger = logging.getLogger(__name__)

# Keyword patterns for routing questions to specific DevOps queries
PATTERNS = {
    "failed_pipelines": re.compile(
        r"(fail|broken|red|error).*(pipelines?|builds?|ci|cd|deploy)", re.IGNORECASE
    ),
    "running_pipelines": re.compile(
        r"(running|in.?progress|active|current).*(pipelines?|builds?|ci|cd|deploy)", re.IGNORECASE
    ),
    "open_prs": re.compile(
        r"(open|active|pending|review).*(prs?|pull.?requests?|merge.?requests?)", re.IGNORECASE
    ),
    "sprint_items": re.compile(
        r"(sprints?|iterations?|current.?sprint)", re.IGNORECASE
    ),
    "open_tasks": re.compile(
        r"(open|active|pending|unresolved).*(tasks?|work.?items?|bugs?|issues?|tickets?|backlogs?)",
        re.IGNORECASE,
    ),
}

# General DevOps trigger — if none of the specific patterns match but the question
# is clearly about DevOps topics. Uses \b...\b but allows trailing 's' for plurals.
GENERAL_DEVOPS_RE = re.compile(
    r"\b(devops|pipelines?|builds?|deploy(?:ment)?s?|releases?|prs?|pull.?requests?|"
    r"work.?items?|sprints?|backlogs?|tasks?|bugs?|issues?|ci/?cd|azure.?devops|wikis?)\b",
    re.IGNORECASE,
)


def matches_devops(question: str) -> bool:
    """Return True if the question appears to be about Azure DevOps."""
    match = GENERAL_DEVOPS_RE.search(question)
    if match:
        logger.info("DevOps keyword match: '%s' in: %s", match.group(), question[:80])
    return bool(match)


def _detect_query_type(question: str) -> str:
    """Detect which DevOps query best matches the question."""
    for qtype, pattern in PATTERNS.items():
        if pattern.search(question):
            return qtype
    return "open_tasks"  # Default


def _format_work_items(items: list[dict]) -> str:
    if not items:
        return "No work items found."
    lines = []
    for item in items:
        fields = item.get("fields", {})
        wid = item.get("id", "?")
        title = fields.get("System.Title", "Untitled")
        state = fields.get("System.State", "?")
        wtype = fields.get("System.WorkItemType", "?")
        assigned = ""
        if fields.get("System.AssignedTo"):
            assigned = fields["System.AssignedTo"].get("displayName", "")
        tags = fields.get("System.Tags", "")
        line = f"- #{wid} [{wtype}] {title} ({state})"
        if assigned:
            line += f" — {assigned}"
        if tags:
            line += f" [{tags}]"
        lines.append(line)
    return "\n".join(lines)


def _format_prs(prs: list[dict]) -> str:
    if not prs:
        return "No pull requests found."
    lines = []
    for pr in prs:
        pr_id = pr.get("pullRequestId", "?")
        title = pr.get("title", "Untitled")
        status = pr.get("status", "?")
        created_by = pr.get("createdBy", {}).get("displayName", "?")
        source = pr.get("sourceRefName", "").replace("refs/heads/", "")
        target = pr.get("targetRefName", "").replace("refs/heads/", "")
        reviewers = ", ".join(
            r.get("displayName", "") for r in pr.get("reviewers", [])
        )
        line = f"- !{pr_id} {title} ({status}) by {created_by} [{source} → {target}]"
        if reviewers:
            line += f" reviewers: {reviewers}"
        lines.append(line)
    return "\n".join(lines)


def _format_builds(builds: list[dict]) -> str:
    if not builds:
        return "No builds found."
    lines = []
    for b in builds:
        build_num = b.get("buildNumber", "?")
        definition = b.get("definition", {}).get("name", "?")
        status = b.get("status", "?")
        result = b.get("result", "")
        requested_by = b.get("requestedFor", {}).get("displayName", "?")
        branch = b.get("sourceBranch", "").replace("refs/heads/", "")
        line = f"- {definition} #{build_num} ({status}"
        if result:
            line += f"/{result}"
        line += f") by {requested_by}"
        if branch:
            line += f" [{branch}]"
        url = b.get("_links", {}).get("web", {}).get("href", "")
        if url:
            line += f" <{url}|View>"
        lines.append(line)
    return "\n".join(lines)


async def query_devops(
    question: str, config: DevOpsConfig, client: DevOpsClient
) -> tuple[str, str]:
    """Execute the right DevOps query based on the question.

    Returns (formatted_results, query_type) for synthesis.
    """
    qtype = _detect_query_type(question)
    project = config.projects[0]  # Use first project by default

    # Check if question mentions a specific project
    for proj in config.projects:
        if proj.lower() in question.lower():
            project = proj
            break

    logger.info("DevOps query: type=%s, project=%s", qtype, project)

    if qtype == "failed_pipelines":
        builds = await client.get_failed_builds(project)
        return _format_builds(builds), "failed pipelines"
    elif qtype == "running_pipelines":
        builds = await client.get_running_builds(project)
        return _format_builds(builds), "running pipelines"
    elif qtype == "open_prs":
        prs = await client.get_pull_requests(project)
        return _format_prs(prs), "open pull requests"
    elif qtype == "sprint_items":
        items = await client.get_sprint_work_items(project)
        return _format_work_items(items), "current sprint work items"
    else:
        items = await client.get_open_work_items(project)
        return _format_work_items(items), "open work items"
