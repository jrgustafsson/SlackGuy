"""Load external database configurations from JSON + env vars."""

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass
class ExternalDbConfig:
    name: str
    display_name: str
    description: str
    env_prefix: str
    schemas: list[str] = field(default_factory=lambda: ["public"])
    routing_keywords: list[str] = field(default_factory=list)
    query_timeout_seconds: int = 10
    max_rows: int = 100
    exclude_tables: list[str] = field(default_factory=list)
    schema_annotations: dict = field(default_factory=dict)

    @property
    def connection_url(self) -> str | None:
        return os.environ.get(f"{self.env_prefix}_URL")


def load_configs(config_path: str) -> list[ExternalDbConfig]:
    path = Path(config_path)
    if not path.exists() or not path.is_file():
        logger.info("External DB config not found at %s — feature disabled", config_path)
        return []

    try:
        with open(path) as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        logger.error("Failed to load external DB config: %s", e)
        return []

    configs = []
    for db in data.get("databases", []):
        cfg = ExternalDbConfig(
            name=db["name"],
            display_name=db.get("display_name", db["name"]),
            description=db.get("description", ""),
            env_prefix=db["env_prefix"],
            schemas=db.get("schemas", ["public"]),
            routing_keywords=db.get("routing_keywords", []),
            query_timeout_seconds=db.get("query_timeout_seconds", 10),
            max_rows=db.get("max_rows", 100),
            exclude_tables=db.get("exclude_tables", []),
            schema_annotations=db.get("schema_annotations", {}),
        )
        url_var = f"{cfg.env_prefix}_URL"
        if cfg.connection_url:
            configs.append(cfg)
            logger.info(
                "Loaded external DB: %s (keywords=%s, env=%s)",
                cfg.name, cfg.routing_keywords, url_var,
            )
        else:
            logger.warning(
                "External DB '%s' skipped — env var %s not set (check that it's passed to the container)",
                cfg.name, url_var,
            )

    logger.info("External DB config summary: %d loaded from %s", len(configs), config_path)
    return configs
