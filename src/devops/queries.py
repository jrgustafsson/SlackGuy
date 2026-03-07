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
        r"(open|active|pending|review).*(prs?|pull.?requests?|merge.?requests?)"
        r"|prs?\b|pull.?requests?\b|merge.?requests?\b",
        re.IGNORECASE,
    ),
    "sprint_items": re.compile(
        r"(sprints?|iterations?|current.?sprint)", re.IGNORECASE
    ),
    "open_tasks": re.compile(
        r"(open|active|pending|unresolved|remaining|assigned).*(tasks?|work.?items?|bugs?|issues?|tickets?|backlogs?)"
        r"|tasks?\b.*\b(have|assigned|for)\b"
        r"|work.?items?\b",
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


def _work_item_url(item: dict) -> str:
    """Build a web URL for a work item from its API URL."""
    api_url = item.get("url", "")
    # API URL: https://dev.azure.com/{org}/{project}/_apis/wit/workItems/{id}
    # Web URL: https://dev.azure.com/{org}/{project}/_workitems/edit/{id}
    if api_url and "/_apis/wit/workItems/" in api_url:
        return api_url.split("/_apis/wit/workItems/")[0] + f"/_workitems/edit/{item.get('id', '')}"
    return ""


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
        url = _work_item_url(item)
        if url:
            line = f"- <{url}|#{wid}> [{wtype}] {title} ({state})"
        else:
            line = f"- #{wid} [{wtype}] {title} ({state})"
        if assigned:
            line += f" — {assigned}"
        if tags:
            line += f" [{tags}]"
        lines.append(line)
    return "\n".join(lines)


def _pr_url(pr: dict) -> str:
    """Build a web URL for a pull request."""
    repo = pr.get("repository", {})
    web_url = repo.get("webUrl", "")
    pr_id = pr.get("pullRequestId", "")
    if web_url and pr_id:
        return f"{web_url}/pullrequest/{pr_id}"
    return ""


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
        url = _pr_url(pr)
        if url:
            line = f"- <{url}|!{pr_id} {title}> ({status}) by {created_by} [{source} → {target}]"
        else:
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


def _extract_person(question: str) -> str | None:
    """Try to extract a person name from the question (e.g. 'Johan', 'does Alice have')."""
    # Match patterns like "does Johan have", "by Johan", "Johan's PRs", "assigned to Johan"
    patterns = [
        re.compile(r"(?:does|did|has|have)\s+(\w+)\s+have", re.IGNORECASE),
        re.compile(r"\bby\s+(\w+)", re.IGNORECASE),
        re.compile(r"(\w+)'s\s+", re.IGNORECASE),
        re.compile(r"assigned\s+to\s+(\w+)", re.IGNORECASE),
        re.compile(r"for\s+(\w+)", re.IGNORECASE),
    ]
    # Words that are never person names
    stop_words = {
        "the", "this", "that", "what", "which", "open", "active", "pending",
        "failed", "running", "current", "any", "all", "our", "my", "me",
        "some", "each", "every", "today", "now", "recently", "project",
        "remaining", "unresolved", "assigned",
    }
    for pat in patterns:
        m = pat.search(question)
        if m:
            name = m.group(1)
            if name.lower() not in stop_words:
                return name
    return None


def _resolve_projects(question: str, config: DevOpsConfig) -> list[str]:
    """Return the list of projects to query — specific one if mentioned, else all.

    Checks both alias names (e.g. 'Oxiom') and real DevOps project names.
    """
    q_lower = question.lower()
    # Check aliases first (friendly product names)
    for alias, devops_name in config.project_aliases.items():
        if alias.lower() in q_lower:
            # Verify the devops_name is in the configured projects
            for proj in config.projects:
                if proj.lower() == devops_name.lower():
                    logger.info("Resolved alias '%s' -> project '%s'", alias, proj)
                    return [proj]
            logger.warning(
                "Alias '%s' matched in question but target '%s' not in projects %s",
                alias, devops_name, config.projects,
            )
    # Check project names directly
    for proj in config.projects:
        if proj.lower() in q_lower:
            logger.info("Resolved project name '%s' from question", proj)
            return [proj]
    logger.info("No project match in question, querying all: %s", config.projects)
    return config.projects


def _filter_by_person(items: list[dict], person: str, name_fields: list[str]) -> list[dict]:
    """Filter items where any of the name_fields contain the person (case-insensitive)."""
    person_lower = person.lower()
    filtered = []
    for item in items:
        for field in name_fields:
            # Support nested dicts (e.g. item["createdBy"]["displayName"])
            val = item
            for part in field.split("."):
                val = val.get(part, {}) if isinstance(val, dict) else {}
            if isinstance(val, str) and person_lower in val.lower():
                filtered.append(item)
                break
    return filtered


async def query_devops(
    question: str, config: DevOpsConfig, client: DevOpsClient
) -> tuple[str, str]:
    """Execute the right DevOps query based on the question.

    Returns (formatted_results, query_type) for synthesis.
    """
    qtype = _detect_query_type(question)
    projects = _resolve_projects(question, config)
    person = _extract_person(question)

    logger.info("DevOps query: type=%s, projects=%s, person=%s", qtype, projects, person)

    if qtype == "failed_pipelines":
        all_builds = []
        for proj in projects:
            all_builds.extend(await client.get_failed_builds(proj))
        if person:
            all_builds = _filter_by_person(all_builds, person, ["requestedFor.displayName"])
        return _format_builds(all_builds), "failed pipelines"
    elif qtype == "running_pipelines":
        all_builds = []
        for proj in projects:
            all_builds.extend(await client.get_running_builds(proj))
        if person:
            all_builds = _filter_by_person(all_builds, person, ["requestedFor.displayName"])
        return _format_builds(all_builds), "running pipelines"
    elif qtype == "open_prs":
        all_prs = []
        for proj in projects:
            all_prs.extend(await client.get_pull_requests(proj))
        if person:
            all_prs = _filter_by_person(
                all_prs, person, ["createdBy.displayName"],
            )
        return _format_prs(all_prs), "open pull requests"
    elif qtype == "sprint_items":
        all_items = []
        for proj in projects:
            all_items.extend(await client.get_sprint_work_items(proj))
        if person:
            all_items = _filter_by_person(all_items, person, ["fields.System.AssignedTo.displayName"])
        return _format_work_items(all_items), "current sprint work items"
    else:
        all_items = []
        for proj in projects:
            all_items.extend(await client.get_open_work_items(proj))
        if person:
            all_items = _filter_by_person(all_items, person, ["fields.System.AssignedTo.displayName"])
        return _format_work_items(all_items), "open work items"
