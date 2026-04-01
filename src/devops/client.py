"""Azure DevOps REST API client."""

import base64
import logging

import httpx
import msal

from src.devops.config import DevOpsConfig

logger = logging.getLogger(__name__)

DEVOPS_BASE = "https://dev.azure.com"
DEVOPS_VSSPS = "https://vssps.dev.azure.com"
DEVOPS_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
API_VERSION = "7.1"

_WI_FIELDS = (
    "System.Title,System.State,System.AssignedTo,"
    "System.WorkItemType,System.CreatedDate,System.ChangedDate,"
    "System.Tags,System.IterationPath,System.Parent"
)


class DevOpsClient:
    def __init__(self, config: DevOpsConfig):
        self.config = config
        self._client: httpx.AsyncClient | None = None

    async def authenticate(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None

        headers: dict[str, str] = {}

        if self.config.auth_method == "pat":
            encoded = base64.b64encode(f":{self.config.pat}".encode()).decode()
            headers["Authorization"] = f"Basic {encoded}"
        elif self.config.auth_method == "service_principal":
            app = msal.ConfidentialClientApplication(
                client_id=self.config.client_id,
                client_credential=self.config.client_secret,
                authority=f"https://login.microsoftonline.com/{self.config.tenant_id}",
            )
            result = app.acquire_token_for_client(
                scopes=[f"{DEVOPS_RESOURCE}/.default"]
            )
            if "access_token" not in result:
                error = result.get("error_description", result.get("error", "Unknown"))
                raise RuntimeError(f"Azure DevOps auth failed: {error}")
            headers["Authorization"] = f"Bearer {result['access_token']}"

        self._client = httpx.AsyncClient(headers=headers, timeout=30.0)
        logger.info("Azure DevOps client authenticated (method=%s)", self.config.auth_method)

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("Not authenticated. Call authenticate() first.")
        return self._client

    @staticmethod
    def _check_auth_redirect(resp: httpx.Response) -> None:
        """Detect 3xx redirects to Azure sign-in pages (expired/invalid token)."""
        if 300 <= resp.status_code < 400:
            location = resp.headers.get("location", "")
            raise httpx.HTTPStatusError(
                f"Azure DevOps auth redirect ({resp.status_code}): "
                f"token may be expired or lack access. Redirect: {location[:200]}",
                request=resp.request,
                response=resp,
            )

    async def _get(self, url: str, params: dict | None = None) -> dict:
        client = self._get_client()
        params = params or {}
        params["api-version"] = API_VERSION
        resp = await client.get(url, params=params)
        self._check_auth_redirect(resp)
        resp.raise_for_status()
        return resp.json()

    async def _post(self, url: str, json_body: dict) -> dict:
        client = self._get_client()
        resp = await client.post(
            url, json=json_body, params={"api-version": API_VERSION}
        )
        resp.raise_for_status()
        return resp.json()

    # ── Projects ──────────────────────────────────────────────────────

    async def list_projects(self) -> list[dict]:
        """List all projects in the organization."""
        url = f"{DEVOPS_BASE}/{self.config.organization}/_apis/projects"
        data = await self._get(url)
        return data.get("value", [])

    # ── Teams & Iterations ──────────────────────────────────────────────

    async def list_teams(self, project: str) -> list[dict]:
        """List all teams in a project."""
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}"
            f"/_apis/projects/{project}/teams"
        )
        data = await self._get(url)
        return data.get("value", [])

    async def get_current_iterations(self, project: str) -> list[str]:
        """Get current iteration paths across all teams in a project."""
        teams = await self.list_teams(project)
        iteration_paths: set[str] = set()
        for team in teams:
            team_name = team.get("name", "")
            if not team_name:
                continue
            try:
                url = (
                    f"{DEVOPS_BASE}/{self.config.organization}/{project}"
                    f"/{team_name}/_apis/work/teamsettings/iterations"
                )
                data = await self._get(url, params={"$timeframe": "current"})
                for it in data.get("value", []):
                    path = it.get("path", "")
                    if path:
                        iteration_paths.add(path)
            except Exception:
                logger.debug("Could not get iterations for team '%s'", team_name)
        return list(iteration_paths)

    # ── Work Items ──────────────────────────────────────────────────────

    async def query_work_items(
        self, project: str, wiql: str, top: int = 50
    ) -> list[dict]:
        """Run a WIQL query and return full work item details."""
        url = f"{DEVOPS_BASE}/{self.config.organization}/{project}/_apis/wit/wiql"
        result = await self._post(url, {"query": wiql})

        ids = [item["id"] for item in result.get("workItems", [])[:top]]
        if not ids:
            return []

        # Fetch full details in batches of 200
        items = []
        base_url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/wit/workitems"
        )
        for i in range(0, len(ids), 200):
            batch = ids[i : i + 200]
            ids_str = ",".join(str(x) for x in batch)
            data = await self._get(
                base_url, params={"ids": ids_str, "fields": _WI_FIELDS}
            )
            items.extend(data.get("value", []))

        return items

    async def get_open_work_items(self, project: str, top: int = 50) -> list[dict]:
        wiql = (
            "SELECT [System.Id] FROM WorkItems "
            "WHERE [System.State] NOT IN ('Closed', 'Done', 'Removed', 'Resolved') "
            "ORDER BY [System.ChangedDate] DESC"
        )
        return await self.query_work_items(project, wiql, top)

    async def get_my_work_items(
        self, project: str, top: int = 50
    ) -> list[dict]:
        wiql = (
            "SELECT [System.Id] FROM WorkItems "
            "WHERE [System.State] NOT IN ('Closed', 'Done', 'Removed') "
            "AND [System.AssignedTo] = @Me "
            "ORDER BY [System.ChangedDate] DESC"
        )
        return await self.query_work_items(project, wiql, top)

    async def get_sprint_work_items(self, project: str, top: int = 50) -> list[dict]:
        # Discover current iterations across all teams (multi-board support)
        try:
            paths = await self.get_current_iterations(project)
        except Exception:
            logger.debug("Could not list teams for %s, falling back to @CurrentIteration", project)
            paths = []

        if paths:
            path_list = ", ".join(f"'{p}'" for p in paths)
            iter_clause = f"[System.IterationPath] IN ({path_list})"
        else:
            iter_clause = "[System.IterationPath] = @CurrentIteration"

        wiql = (
            f"SELECT [System.Id] FROM WorkItems "
            f"WHERE [System.State] NOT IN ('Closed', 'Done', 'Removed') "
            f"AND {iter_clause} "
            f"ORDER BY [System.ChangedDate] DESC"
        )
        return await self.query_work_items(project, wiql, top)

    async def create_work_item(
        self,
        project: str,
        work_item_type: str,
        title: str,
        description: str = "",
        assigned_to: str = "",
        tags: str = "",
    ) -> dict:
        """Create a work item (Task, Bug, User Story, etc.) via JSON Patch."""
        client = self._get_client()
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/wit/workitems/${work_item_type}"
        )
        ops = [
            {"op": "add", "path": "/fields/System.Title", "value": title},
        ]
        if description:
            ops.append({"op": "add", "path": "/fields/System.Description", "value": description})
        if assigned_to:
            ops.append({"op": "add", "path": "/fields/System.AssignedTo", "value": assigned_to})
        if tags:
            ops.append({"op": "add", "path": "/fields/System.Tags", "value": tags})

        resp = await client.patch(
            url,
            json=ops,
            params={"api-version": API_VERSION},
            headers={"Content-Type": "application/json-patch+json"},
        )
        resp.raise_for_status()
        return resp.json()

    async def get_all_sprint_items(
        self, project: str, iteration: str | None = None, top: int = 200
    ) -> list[dict]:
        """Get ALL work items in current sprints (including done/closed).

        Discovers current iterations across all teams in the project,
        so multiple sprint boards are supported.
        """
        if iteration:
            where_clause = f"[System.IterationPath] UNDER '{iteration}'"
        else:
            # Discover current iterations from all teams
            try:
                paths = await self.get_current_iterations(project)
            except Exception:
                logger.debug("Could not list teams for %s, falling back to @CurrentIteration", project)
                paths = []

            if paths:
                path_list = ", ".join(f"'{p}'" for p in paths)
                where_clause = f"[System.IterationPath] IN ({path_list})"
                logger.info("Sprint items: querying %d iteration(s) for %s", len(paths), project)
            else:
                where_clause = "[System.IterationPath] = @CurrentIteration"

        wiql = (
            f"SELECT [System.Id] FROM WorkItems "
            f"WHERE {where_clause} "
            f"ORDER BY [System.WorkItemType] DESC"
        )
        return await self.query_work_items(project, wiql, top)

    async def get_work_items_by_ids(self, project: str, ids: list[int]) -> list[dict]:
        """Batch-fetch work items by ID."""
        if not ids:
            return []
        base_url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/wit/workitems"
        )
        items = []
        for i in range(0, len(ids), 200):
            batch = ids[i : i + 200]
            ids_str = ",".join(str(x) for x in batch)
            data = await self._get(
                base_url, params={"ids": ids_str, "fields": _WI_FIELDS}
            )
            items.extend(data.get("value", []))
        return items

    async def get_pr_work_item_refs(
        self, project: str, repo_id: str, pr_id: int
    ) -> list[dict]:
        """Get work items linked to a specific PR."""
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/git/repositories/{repo_id}/pullrequests/{pr_id}/workitems"
        )
        data = await self._get(url)
        return data.get("value", [])

    # ── Pull Requests ───────────────────────────────────────────────────

    async def get_pull_requests(
        self, project: str, status: str = "active", top: int = 50
    ) -> list[dict]:
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/git/pullrequests"
        )
        data = await self._get(
            url, params={"searchCriteria.status": status, "$top": str(top)}
        )
        return data.get("value", [])

    async def get_completed_pull_requests(
        self, project: str, top: int = 100
    ) -> list[dict]:
        """Get recently completed (merged) PRs."""
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/git/pullrequests"
        )
        data = await self._get(
            url, params={"searchCriteria.status": "completed", "$top": str(top)}
        )
        return data.get("value", [])

    # ── Pipelines / Builds ──────────────────────────────────────────────

    async def get_builds(
        self,
        project: str,
        status: str | None = None,
        result_filter: str | None = None,
        top: int = 20,
    ) -> list[dict]:
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}/_apis/build/builds"
        )
        params: dict[str, str] = {"$top": str(top)}
        if status:
            params["statusFilter"] = status
        if result_filter:
            params["resultFilter"] = result_filter
        data = await self._get(url, params=params)
        return data.get("value", [])

    async def get_failed_builds(self, project: str, top: int = 20) -> list[dict]:
        return await self.get_builds(project, result_filter="failed", top=top)

    async def get_running_builds(self, project: str, top: int = 10) -> list[dict]:
        return await self.get_builds(project, status="inProgress", top=top)

    # ── Git Repositories ────────────────────────────────────────────────

    async def list_repositories(self, project: str) -> list[dict]:
        """List all Git repositories in a project."""
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/git/repositories"
        )
        data = await self._get(url)
        return data.get("value", [])

    async def list_repo_items(
        self, project: str, repo: str, path: str = "/", recursion: str = "full"
    ) -> list[dict]:
        """List items (files/folders) in a Git repository."""
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/git/repositories/{repo}/items"
        )
        data = await self._get(
            url, params={"scopePath": path, "recursionLevel": recursion}
        )
        return data.get("value", [])

    async def get_repo_file_content(
        self, project: str, repo: str, path: str
    ) -> str:
        """Get the text content of a file from a Git repository."""
        client = self._get_client()
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/git/repositories/{repo}/items"
        )
        resp = await client.get(
            url,
            params={"path": path, "api-version": API_VERSION},
            headers={"Accept": "text/plain"},
        )
        self._check_auth_redirect(resp)
        resp.raise_for_status()
        return resp.text

    # ── Wiki ────────────────────────────────────────────────────────────

    async def list_wikis(self, project: str) -> list[dict]:
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}/_apis/wiki/wikis"
        )
        data = await self._get(url)
        return data.get("value", [])

    async def get_wiki_pages(
        self, project: str, wiki_id: str, path: str = "/"
    ) -> list[dict]:
        """List wiki pages recursively under a path."""
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/wiki/wikis/{wiki_id}/pages"
        )
        data = await self._get(
            url, params={"path": path, "recursionLevel": "full"}
        )
        pages = []
        self._collect_pages(data, pages)
        return pages

    def _collect_pages(self, page: dict, result: list[dict]) -> None:
        if page.get("path"):
            result.append({
                "id": page.get("id"),
                "path": page.get("path", ""),
                "url": page.get("remoteUrl", ""),
                "order": page.get("order", 0),
            })
        for child in page.get("subPages", []):
            self._collect_pages(child, result)

    async def get_wiki_page_content(
        self, project: str, wiki_id: str, path: str
    ) -> str:
        """Get the markdown content of a wiki page."""
        client = self._get_client()
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/wiki/wikis/{wiki_id}/pages"
        )
        resp = await client.get(
            url,
            params={"path": path, "includeContent": "true", "api-version": API_VERSION},
        )
        self._check_auth_redirect(resp)
        resp.raise_for_status()
        data = resp.json()
        return data.get("content", "")

    # ── Work Item Updates ──────────────────────────────────────────────

    async def get_work_item_detail(self, project: str, work_item_id: int) -> dict:
        """Fetch a single work item with full fields including Description and AreaPath."""
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/wit/workitems/{work_item_id}"
        )
        # $expand=all returns all fields + relations; can't combine with fields= param
        return await self._get(url, params={"$expand": "all"})

    async def update_work_item(
        self,
        project: str,
        work_item_id: int,
        fields: dict[str, str] | None = None,
        comment: str | None = None,
    ) -> dict:
        """Update work item fields and/or add a comment via JSON Patch."""
        client = self._get_client()
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/wit/workitems/{work_item_id}"
        )
        ops = []
        if fields:
            for field_path, value in fields.items():
                ops.append({"op": "add", "path": f"/fields/{field_path}", "value": value})
        if comment:
            ops.append({
                "op": "add",
                "path": "/fields/System.History",
                "value": comment,
            })

        resp = await client.patch(
            url,
            json=ops,
            params={"api-version": API_VERSION},
            headers={"Content-Type": "application/json-patch+json"},
        )
        if resp.status_code >= 400:
            logger.warning(
                "update_work_item #%d failed (%d): %s",
                work_item_id, resp.status_code, resp.text[:500],
            )
        resp.raise_for_status()
        return resp.json()

    async def get_pr_threads(
        self, project: str, repo_id: str, pr_id: int
    ) -> list[dict]:
        """Get all comment threads on a pull request."""
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/git/repositories/{repo_id}/pullrequests/{pr_id}/threads"
        )
        data = await self._get(url)
        return data.get("value", [])

    async def create_pr_comment(
        self, project: str, repo_id: str, pr_id: int,
        thread_id: int, content: str,
    ) -> dict:
        """Add a reply comment to an existing PR thread."""
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/git/repositories/{repo_id}/pullrequests/{pr_id}"
            f"/threads/{thread_id}/comments"
        )
        return await self._post(url, {"content": content, "commentType": 1})

    async def update_pr_thread_status(
        self, project: str, repo_id: str, pr_id: int,
        thread_id: int, status: str = "fixed",
    ) -> dict:
        """Update a PR thread status (e.g. 'fixed', 'closed', 'active')."""
        client = self._get_client()
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/git/repositories/{repo_id}/pullrequests/{pr_id}"
            f"/threads/{thread_id}"
        )
        resp = await client.patch(
            url,
            json={"status": status},
            params={"api-version": API_VERSION},
        )
        resp.raise_for_status()
        return resp.json()

    async def create_pull_request(
        self,
        project: str,
        repo_id: str,
        source_branch: str,
        target_branch: str,
        title: str,
        description: str = "",
        work_item_ids: list[int] | None = None,
        is_draft: bool = True,
    ) -> dict:
        """Create a pull request and optionally link work items."""
        client = self._get_client()
        url = (
            f"{DEVOPS_BASE}/{self.config.organization}/{project}"
            f"/_apis/git/repositories/{repo_id}/pullrequests"
        )
        body: dict = {
            "sourceRefName": f"refs/heads/{source_branch}",
            "targetRefName": f"refs/heads/{target_branch}",
            "title": title,
            "description": description,
            "isDraft": is_draft,
        }
        if work_item_ids:
            body["workItemRefs"] = [{"id": str(wi_id)} for wi_id in work_item_ids]

        resp = await client.post(
            url, json=body, params={"api-version": API_VERSION}
        )
        resp.raise_for_status()
        return resp.json()

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()
            self._client = None
