"""Load connector configurations from JSON + env vars."""

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class ConnectorConfig:
    name: str
    type: str  # "sharepoint", "confluence", "gdrive", etc.
    display_name: str = ""
    scope: str = "global"
    sync_interval_hours: int = 6
    file_extensions: list[str] = field(
        default_factory=lambda: [".docx", ".pdf", ".txt", ".md", ".xlsx", ".pptx"]
    )
    max_file_size_mb: int = 20

    # SharePoint-specific
    tenant_id: str = ""
    client_id: str = ""
    site_ids: list[str] = field(default_factory=list)
    drive_ids: list[str] = field(default_factory=list)
    folder_paths: list[str] = field(default_factory=list)

    @property
    def client_secret(self) -> str | None:
        """Load client secret from env var: CONNECTOR_<NAME>_CLIENT_SECRET."""
        return os.environ.get(f"CONNECTOR_{self.name.upper()}_CLIENT_SECRET")


def load_configs(config_path: str) -> list[ConnectorConfig]:
    path = Path(config_path)
    if not path.exists() or not path.is_file():
        logger.info("Connector config not found at %s — feature disabled", config_path)
        return []

    try:
        with open(path) as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        logger.error("Failed to load connector config: %s", e)
        return []

    configs = []
    for entry in data.get("connectors", []):
        cfg = ConnectorConfig(
            name=entry["name"],
            type=entry["type"],
            display_name=entry.get("display_name", entry["name"]),
            scope=entry.get("scope", "global"),
            sync_interval_hours=entry.get("sync_interval_hours", 6),
            file_extensions=entry.get(
                "file_extensions",
                [".docx", ".pdf", ".txt", ".md", ".xlsx", ".pptx"],
            ),
            max_file_size_mb=entry.get("max_file_size_mb", 20),
            tenant_id=entry.get("tenant_id", ""),
            client_id=entry.get("client_id", ""),
            site_ids=entry.get("site_ids", []),
            drive_ids=entry.get("drive_ids", []),
            folder_paths=entry.get("folder_paths", []),
        )

        if cfg.type == "sharepoint":
            secret_var = f"CONNECTOR_{cfg.name.upper()}_CLIENT_SECRET"
            if not cfg.tenant_id or not cfg.client_id:
                logger.warning(
                    "Connector '%s' skipped — missing tenant_id or client_id", cfg.name
                )
                continue
            if not cfg.client_secret:
                logger.warning(
                    "Connector '%s' skipped — env var %s not set", cfg.name, secret_var
                )
                continue

        configs.append(cfg)
        logger.info("Loaded connector: %s (type=%s)", cfg.name, cfg.type)

    logger.info("Connector config summary: %d loaded from %s", len(configs), config_path)
    return configs
