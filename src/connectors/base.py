"""Abstract base class for document source connectors."""

import abc
from dataclasses import dataclass

from src.connectors.config import ConnectorConfig


@dataclass
class DocumentInfo:
    """Metadata about a discovered document."""

    external_id: str
    title: str
    web_url: str
    modified_at: str  # ISO format
    modified_by: str
    size_bytes: int
    file_extension: str


@dataclass
class DocumentContent:
    """Parsed content of a document."""

    info: DocumentInfo
    text: str


class BaseConnector(abc.ABC):
    """Abstract connector for external document sources."""

    def __init__(self, config: ConnectorConfig):
        self.config = config

    @abc.abstractmethod
    async def authenticate(self) -> None:
        """Authenticate with the external service."""

    @abc.abstractmethod
    async def list_documents(self) -> list[DocumentInfo]:
        """List all documents available for sync."""

    @abc.abstractmethod
    async def download_document(self, doc: DocumentInfo) -> bytes:
        """Download raw document content."""

    @abc.abstractmethod
    async def close(self) -> None:
        """Clean up connections."""
