"""Azure DevOps integration — on-demand queries for work items, PRs, pipelines."""

from src.devops.config import DevOpsConfig

_config: DevOpsConfig | None = None


def set_config(config: DevOpsConfig | None) -> None:
    global _config
    _config = config


def get_config() -> DevOpsConfig | None:
    return _config
