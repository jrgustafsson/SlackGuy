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

    @property
    def auth_method(self) -> str:
        if self.pat:
            return "pat"
        if self.tenant_id and self.client_id and self.client_secret:
            return "service_principal"
        return "none"


def load_config() -> DevOpsConfig | None:
    """Load Azure DevOps config from env vars. Returns None if not configured."""
    org = os.environ.get("AZURE_DEVOPS_ORG", "")
    projects_raw = os.environ.get("AZURE_DEVOPS_PROJECTS", "")

    if not org or not projects_raw:
        return None

    projects = [p.strip() for p in projects_raw.split(",") if p.strip()]
    if not projects:
        return None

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
    )

    if config.auth_method == "none":
        logger.warning(
            "Azure DevOps org/projects set but no auth configured — "
            "set AZURE_DEVOPS_PAT or AZURE_DEVOPS_TENANT_ID + CLIENT_ID + CLIENT_SECRET"
        )
        return None

    logger.info(
        "Azure DevOps configured: org=%s, projects=%s, auth=%s, wikis=%s",
        config.organization, config.projects, config.auth_method, config.sync_wikis,
    )
    return config
