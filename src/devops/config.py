"""Azure DevOps configuration from env vars."""

import logging
import os
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class DevOpsConfig:
    organization: str
    projects: list[str]
    # Auth: either PAT or Azure AD service principal
    pat: str = ""
    tenant_id: str = ""
    client_id: str = ""
    client_secret: str = ""
    # Wiki sync
    sync_wikis: bool = False
    wiki_sync_interval_hours: int = 6
    # Git repo sync — list of "project/repoName" to sync docs from
    sync_repos: list[str] = field(default_factory=list)
    repo_file_patterns: list[str] = field(default_factory=lambda: ["*.md", "*.txt", "*.rst"])
    repo_sync_interval_hours: int = 6
    # Display name aliases: {"Oxiom": "globalConnectivity", "Tracker": "assetTracker"}
    # Maps friendly/product names → Azure DevOps project names
    project_aliases: dict[str, str] = field(default_factory=dict)

    @property
    def auth_method(self) -> str:
        if self.pat:
            return "pat"
        if self.tenant_id and self.client_id and self.client_secret:
            return "service_principal"
        return "none"

    def display_name(self, project: str) -> str:
        """Return the friendly alias for a project, or the project name itself."""
        for alias, devops_name in self.project_aliases.items():
            if devops_name.lower() == project.lower():
                return alias
        return project

    def resolve_project(self, name: str) -> str | None:
        """Resolve a user-typed name (alias or project) to the real DevOps project name."""
        name_lower = name.lower()
        # Check aliases first
        for alias, devops_name in self.project_aliases.items():
            if alias.lower() == name_lower:
                return devops_name
        # Check project names directly
        for proj in self.projects:
            if proj.lower() == name_lower:
                return proj
        return None


def load_config() -> DevOpsConfig | None:
    """Load Azure DevOps config from env vars. Returns None if not configured."""
    org = os.environ.get("AZURE_DEVOPS_ORG", "")
    projects_raw = os.environ.get("AZURE_DEVOPS_PROJECTS", "")

    if not org or not projects_raw:
        return None

    projects = [p.strip() for p in projects_raw.split(",") if p.strip()]
    if not projects:
        return None

    # Parse project aliases: "Oxiom:globalConnectivity,Tracker:assetTracker"
    aliases_raw = os.environ.get("AZURE_DEVOPS_PROJECT_ALIASES", "")
    aliases: dict[str, str] = {}
    for pair in aliases_raw.split(","):
        pair = pair.strip()
        if ":" in pair:
            alias, devops_name = pair.split(":", 1)
            alias, devops_name = alias.strip(), devops_name.strip()
            if alias and devops_name:
                aliases[alias] = devops_name

    # Parse sync repos: "project/repoName,project2/otherRepo"
    sync_repos_raw = os.environ.get("AZURE_DEVOPS_SYNC_REPOS", "")
    sync_repos = [r.strip() for r in sync_repos_raw.split(",") if r.strip()]

    # Parse file patterns: "*.md,*.txt,*.rst" (default if empty)
    repo_patterns_raw = os.environ.get("AZURE_DEVOPS_REPO_FILE_PATTERNS", "")
    repo_patterns = (
        [p.strip() for p in repo_patterns_raw.split(",") if p.strip()]
        if repo_patterns_raw.strip()
        else ["*.md", "*.txt", "*.rst"]
    )

    config = DevOpsConfig(
        organization=org,
        projects=projects,
        pat=os.environ.get("AZURE_DEVOPS_PAT", ""),
        tenant_id=os.environ.get("AZURE_DEVOPS_TENANT_ID", ""),
        client_id=os.environ.get("AZURE_DEVOPS_CLIENT_ID", ""),
        client_secret=os.environ.get("AZURE_DEVOPS_CLIENT_SECRET", ""),
        sync_wikis="true" in os.environ.get("AZURE_DEVOPS_SYNC_WIKIS", "").lower(),
        wiki_sync_interval_hours=int(
            os.environ.get("AZURE_DEVOPS_WIKI_SYNC_INTERVAL_HOURS", "6")
        ),
        sync_repos=sync_repos,
        repo_file_patterns=repo_patterns,
        repo_sync_interval_hours=int(
            os.environ.get("AZURE_DEVOPS_REPO_SYNC_INTERVAL_HOURS", "6")
        ),
        project_aliases=aliases,
    )

    if config.auth_method == "none":
        logger.warning(
            "Azure DevOps org/projects set but no auth configured — "
            "set AZURE_DEVOPS_PAT or AZURE_DEVOPS_TENANT_ID + CLIENT_ID + CLIENT_SECRET"
        )
        return None

    logger.info(
        "Azure DevOps configured: org=%s, projects=%s, aliases=%s, auth=%s, wikis=%s, repos=%s",
        config.organization, config.projects, config.project_aliases or "none",
        config.auth_method, config.sync_wikis, config.sync_repos or "none",
    )
    return config
