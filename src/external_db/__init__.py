"""External database querying package."""

from src.external_db.config import ExternalDbConfig

_configs: list[ExternalDbConfig] = []


def set_configs(configs: list[ExternalDbConfig]) -> None:
    global _configs
    _configs = configs


def get_configs() -> list[ExternalDbConfig]:
    return _configs
