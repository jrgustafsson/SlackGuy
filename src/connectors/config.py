"""Load connector configurations from JSON file and/or env vars.

Connectors can be defined entirely via environment variables, making it easy
to run multiple environments without separate JSON config files.

Env var pattern (discovers connectors by scanning for CONNECTOR_<NAME>_TYPE):

    CONNECTOR_TEAMSP_TYPE=sharepoint
    CONNECTOR_TEAMSP_TENANT_ID=...
    CONNECTOR_TEAMSP_CLIENT_ID=...
    CONNECTOR_TEAMSP_CLIENT_SECRET=...
    CONNECTOR_TEAMSP_SITE_IDS=site-id-1,site-id-2
    CONNECTOR_TEAMSP_FOLDER_PATHS=General,Knowledge Base
    CONNECTOR_TEAMSP_DISPLAY_NAME=Team SharePoint
    CONNECTOR_TEAMSP_SCOPE=global
    CONNECTOR_TEAMSP_SYNC_INTERVAL_HOURS=6
    CONNECTOR_TEAMSP_FILE_EXTENSIONS=.docx,.pdf,.txt,.md,.xlsx,.pptx
    CONNECTOR_TEAMSP_MAX_FILE_SIZE_MB=20

Env var connectors are merged with JSON connectors. If both define the same
name, the env var version wins.
"""

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

_ENV_PREFIX = "CONNECTOR_"
_ENV_TYPE_SUFFIX = "_TYPE"

# Fields that should not be treated as connector config keys
_META_SUFFIXES = {"_TYPE", "_CLIENT_SECRET"}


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


def _parse_csv(value: str) -> list[str]:
    """Split a comma-separated env var value into a list, stripping whitespace."""
    return [v.strip() for v in value.split(",") if v.strip()]


def _parse_semicolons(value: str) -> list[str]:
    """Split a semicolon-separated env var value into a list.

    Used for fields whose values contain commas (e.g. SharePoint site IDs:
    ``hostname,guid1,guid2``).
    """
    return [v.strip() for v in value.split(";") if v.strip()]


def _load_from_env() -> list[ConnectorConfig]:
    """Discover connectors defined via CONNECTOR_<NAME>_TYPE env vars."""
    # Find all CONNECTOR_<NAME>_TYPE vars to discover connector names
    names: dict[str, str] = {}  # {NAME: type}
    for key, value in os.environ.items():
        if key.startswith(_ENV_PREFIX) and key.endswith(_ENV_TYPE_SUFFIX):
            # Extract NAME from CONNECTOR_<NAME>_TYPE
            name = key[len(_ENV_PREFIX):-len(_ENV_TYPE_SUFFIX)].lower()
            if name and value.strip():
                names[name] = value.strip().lower()

    configs = []
    for name, connector_type in names.items():
        prefix = f"CONNECTOR_{name.upper()}_"

        def env(suffix: str, default: str = "") -> str:
            return os.environ.get(f"{prefix}{suffix}", default)

        cfg = ConnectorConfig(
            name=name,
            type=connector_type,
            display_name=env("DISPLAY_NAME") or name,
            scope=env("SCOPE", "global"),
            sync_interval_hours=int(env("SYNC_INTERVAL_HOURS", "6")),
            file_extensions=_parse_csv(env("FILE_EXTENSIONS")) or [
                ".docx", ".pdf", ".txt", ".md", ".xlsx", ".pptx"
            ],
            max_file_size_mb=int(env("MAX_FILE_SIZE_MB", "20")),
            tenant_id=env("TENANT_ID"),
            client_id=env("CLIENT_ID"),
            site_ids=_parse_semicolons(env("SITE_IDS")),
            drive_ids=_parse_semicolons(env("DRIVE_IDS")),
            folder_paths=_parse_csv(env("FOLDER_PATHS")),
        )
        configs.append(cfg)
        logger.info("Loaded connector from env: %s (type=%s)", name, connector_type)

    return configs


def _load_from_json(config_path: str) -> list[ConnectorConfig]:
    """Load connectors from a JSON config file."""
    path = Path(config_path)
    if not path.exists() or not path.is_file():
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
        configs.append(cfg)
        logger.info("Loaded connector from JSON: %s (type=%s)", cfg.name, cfg.type)

    return configs


def _validate(cfg: ConnectorConfig) -> bool:
    """Validate a connector config. Returns True if valid, logs and returns False otherwise."""
    if cfg.type == "sharepoint":
        if not cfg.tenant_id or not cfg.client_id:
            logger.warning("Connector '%s' skipped — missing tenant_id or client_id", cfg.name)
            return False
        secret_var = f"CONNECTOR_{cfg.name.upper()}_CLIENT_SECRET"
        if not cfg.client_secret:
            logger.warning("Connector '%s' skipped — env var %s not set", cfg.name, secret_var)
            return False
    return True


def load_configs(config_path: str) -> list[ConnectorConfig]:
    """Load connectors from JSON file + env vars. Env vars win on name conflict."""
    json_configs = _load_from_json(config_path)
    env_configs = _load_from_env()

    # Merge: env vars override JSON configs with the same name
    by_name: dict[str, ConnectorConfig] = {}
    for cfg in json_configs:
        by_name[cfg.name] = cfg
    for cfg in env_configs:
        by_name[cfg.name] = cfg

    # Validate
    configs = [cfg for cfg in by_name.values() if _validate(cfg)]

    if configs:
        logger.info("Connector config summary: %d connector(s) loaded", len(configs))
    elif json_configs or env_configs:
        logger.warning("No valid connectors after validation — check config and env vars")

    return configs
