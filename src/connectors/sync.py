"""Sync orchestration — crawl external sources, parse, and ingest into Graphiti."""

import asyncio
import logging
import uuid
from datetime import datetime, timezone

from src.connectors.base import BaseConnector, DocumentInfo
from src.connectors.config import ConnectorConfig
from src.connectors.parser import parse_document
from src.connectors.sharepoint import SharePointConnector
from src.db.database import async_session
from src.db.models import ConnectorDocument, Learning
from src.graph.client import add_episode
from src.knowledge.ingestion import _split_into_chunks, _scope_to_group_id

logger = logging.getLogger(__name__)

# Delay between episode ingestions to respect rate limits
_INTER_EPISODE_DELAY = 3.0

# Minimum text length to be worth ingesting
_MIN_TEXT_LENGTH = 50

# Maximum characters per chunk for Graphiti episodes
_CHUNK_THRESHOLD = 1500


def _create_connector(config: ConnectorConfig) -> BaseConnector:
    if config.type == "sharepoint":
        return SharePointConnector(config)
    raise ValueError(f"Unknown connector type: {config.type}")


async def _get_synced_docs(connector_name: str) -> dict[str, ConnectorDocument]:
    """Load existing sync state for a connector, keyed by external_id."""
    from sqlalchemy import select

    async with async_session() as session:
        result = await session.execute(
            select(ConnectorDocument).where(
                ConnectorDocument.connector_name == connector_name
            )
        )
        docs = result.scalars().all()
    return {doc.external_id: doc for doc in docs}


async def _upsert_connector_doc(
    connector_name: str,
    doc: DocumentInfo,
    learning_id: uuid.UUID,
) -> None:
    """Create or update a ConnectorDocument sync record."""
    from sqlalchemy import select

    async with async_session() as session:
        result = await session.execute(
            select(ConnectorDocument).where(
                ConnectorDocument.connector_name == connector_name,
                ConnectorDocument.external_id == doc.external_id,
            )
        )
        existing = result.scalar_one_or_none()

        if existing:
            existing.last_modified = doc.modified_at
            existing.last_synced = datetime.now(timezone.utc)
            existing.learning_id = learning_id
            existing.title = doc.title
            existing.external_url = doc.web_url
        else:
            cd = ConnectorDocument(
                id=uuid.uuid4(),
                connector_name=connector_name,
                external_id=doc.external_id,
                external_url=doc.web_url,
                title=doc.title,
                last_modified=doc.modified_at,
                last_synced=datetime.now(timezone.utc),
                learning_id=learning_id,
            )
            session.add(cd)

        await session.commit()


async def _ingest_document(
    text: str,
    doc: DocumentInfo,
    config: ConnectorConfig,
) -> Learning:
    """Ingest parsed document text into Graphiti + PostgreSQL Learning."""
    group_id = _scope_to_group_id(config.scope, "connector", None)
    metadata = {
        "author_name": doc.modified_by or config.display_name,
        "source_url": doc.web_url,
        "source_type": config.type,
        "document_title": doc.title,
    }

    # Prefix content with document attribution
    attributed_text = f"(From {config.display_name} — {doc.title}): {text}"

    chunks = (
        _split_into_chunks(attributed_text)
        if len(attributed_text) > _CHUNK_THRESHOLD
        else [attributed_text]
    )

    episode_ids = []
    for chunk in chunks:
        if episode_ids:
            await asyncio.sleep(_INTER_EPISODE_DELAY)
        ep_id = await add_episode(
            content=chunk,
            source=config.type,
            metadata=metadata,
            group_id=group_id,
        )
        episode_ids.append(ep_id)
        logger.info(
            "Connector episode created: %s (doc: %s, chunk %d/%d)",
            ep_id, doc.title, len(episode_ids), len(chunks),
        )

    learning = Learning(
        id=uuid.uuid4(),
        graphiti_ep_id=episode_ids[0] if episode_ids else "",
        original_text=text,
        scope=config.scope,
        author_id=f"connector:{config.name}",
        author_name=doc.modified_by or config.display_name,
        source_url=doc.web_url,
        source_type=config.type,
    )

    async with async_session() as session:
        session.add(learning)
        await session.commit()
        await session.refresh(learning)

    logger.info("Connector learning stored: %s (%d episodes)", learning.id, len(episode_ids))
    return learning


async def sync_connector(config: ConnectorConfig) -> int:
    """Run a full sync for a single connector. Returns number of documents synced."""
    logger.info("Starting sync for connector '%s' (type=%s)", config.name, config.type)

    connector = _create_connector(config)
    try:
        await connector.authenticate()
    except Exception:
        logger.exception("Authentication failed for connector '%s'", config.name)
        return 0

    try:
        documents = await connector.list_documents()
    except Exception:
        logger.exception("Failed to list documents for connector '%s'", config.name)
        await connector.close()
        return 0

    synced_docs = await _get_synced_docs(config.name)
    synced_count = 0

    for doc in documents:
        try:
            # Skip if already synced and not modified
            existing = synced_docs.get(doc.external_id)
            if existing and existing.last_modified == doc.modified_at:
                logger.debug("Skipping unchanged document: %s", doc.title)
                continue

            # If document was updated, soft-delete the old learning
            if existing and existing.learning_id:
                async with async_session() as session:
                    from sqlalchemy import select

                    result = await session.execute(
                        select(Learning).where(Learning.id == existing.learning_id)
                    )
                    old_learning = result.scalar_one_or_none()
                    if old_learning:
                        old_learning.is_deleted = True
                        await session.commit()
                        logger.info("Marked old learning %s as deleted (doc updated)", old_learning.id)

            # Download and parse
            raw = await connector.download_document(doc)
            text = parse_document(raw, doc.file_extension)

            if len(text.strip()) < _MIN_TEXT_LENGTH:
                logger.debug("Skipping %s — too little text (%d chars)", doc.title, len(text))
                continue

            # Ingest into Graphiti + PostgreSQL
            learning = await _ingest_document(text, doc, config)

            # Track sync state
            await _upsert_connector_doc(config.name, doc, learning.id)
            synced_count += 1

        except Exception:
            logger.exception("Failed to sync document '%s'", doc.title)
            continue

    await connector.close()
    logger.info(
        "Connector '%s' sync complete: %d/%d documents synced",
        config.name, synced_count, len(documents),
    )
    return synced_count


async def sync_all_connectors(configs: list[ConnectorConfig]) -> dict[str, int]:
    """Sync all configured connectors sequentially. Returns {name: count} map."""
    results = {}
    for config in configs:
        count = await sync_connector(config)
        results[config.name] = count
    return results
