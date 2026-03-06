"""Document source connectors package."""

from src.connectors.config import ConnectorConfig

_configs: list[ConnectorConfig] = []


def set_configs(configs: list[ConnectorConfig]) -> None:
    global _configs
    _configs = configs


def get_configs() -> list[ConnectorConfig]:
    return _configs
