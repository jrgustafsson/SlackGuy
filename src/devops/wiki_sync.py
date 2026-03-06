"""Periodic sync of Azure DevOps wiki pages into the knowledge graph."""

import asyncio
import logging
import uuid
from datetime import datetime, timezone

from src.db.database import async_session
from src.db.models import ConnectorDocument, Learning
from src.devops.client import DevOpsClient
from src.devops.config import DevOpsConfig
from src.graph.client import add_episode
from src.knowledge.ingestion import _split_into_chunks

logger = logging.getLogger(__name__)

_INTER_EPISODE_DELAY = 3.0
_CHUNK_THRESHOLD = 1500
_MIN_TEXT_LENGTH = 50


async def sync_wiki(config: DevOpsConfig, client: DevOpsClient) -> int:
    """Sync all wiki pages from all projects into the knowledge graph."""
    synced = 0

    for project in config.projects:
        try:
            wikis = await client.list_wikis(project)
        except Exception:
            logger.exception("Failed to list wikis for project %s", project)
            continue

        for wiki in wikis:
            wiki_id = wiki.get("id", "")
            wiki_name = wiki.get("name", "")
            logger.info("Syncing wiki '%s' in project '%s'", wiki_name, project)

            try:
                pages = await client.get_wiki_pages(project, wiki_id)
            except Exception:
                logger.exception("Failed to list wiki pages for %s/%s", project, wiki_name)
                continue

            for page in pages:
                try:
                    count = await _sync_wiki_page(
                        config, client, project, wiki_id, wiki_name, page
                    )
                    synced += count
                except Exception:
                    logger.exception(
                        "Failed to sync wiki page %s in %s/%s",
                        page.get("path"), project, wiki_name,
                    )

    logger.info("Wiki sync complete: %d pages synced", synced)
    return synced


async def _sync_wiki_page(
    config: DevOpsConfig,
    client: DevOpsClient,
    project: str,
    wiki_id: str,
    wiki_name: str,
    page: dict,
) -> int:
    """Sync a single wiki page. Returns 1 if synced, 0 if skipped."""
    page_path = page.get("path", "")
    page_url = page.get("url", "")
    connector_name = f"devops_wiki_{config.organization}"
    external_id = f"{project}/{wiki_id}{page_path}"

    # Check if already synced
    from sqlalchemy import select

    async with async_session() as session:
        result = await session.execute(
            select(ConnectorDocument).where(
                ConnectorDocument.connector_name == connector_name,
                ConnectorDocument.external_id == external_id,
            )
        )
        existing = result.scalar_one_or_none()

    # Get page content
    content = await client.get_wiki_page_content(project, wiki_id, page_path)
    if len(content.strip()) < _MIN_TEXT_LENGTH:
        return 0

    # If already synced with same content length, skip (wiki API doesn't expose modified date easily)
    if existing and existing.title == f"{len(content)}":
        return 0

    # Soft-delete old learning if re-syncing
    if existing and existing.learning_id:
        async with async_session() as session:
            result = await session.execute(
                select(Learning).where(Learning.id == existing.learning_id)
            )
            old = result.scalar_one_or_none()
            if old:
                old.is_deleted = True
                await session.commit()

    # Build web URL for the wiki page
    web_url = (
        page_url
        or f"https://dev.azure.com/{config.organization}/{project}/_wiki/wikis/{wiki_name}{page_path}"
    )

    # Ingest into Graphiti
    attributed = f"(From Azure DevOps Wiki — {wiki_name}{page_path}): {content}"
    chunks = (
        _split_into_chunks(attributed)
        if len(attributed) > _CHUNK_THRESHOLD
        else [attributed]
    )

    episode_ids = []
    for chunk in chunks:
        if episode_ids:
            await asyncio.sleep(_INTER_EPISODE_DELAY)
        ep_id = await add_episode(
            content=chunk,
            source="azure_devops_wiki",
            metadata={
                "author_name": f"DevOps Wiki ({wiki_name})",
                "source_url": web_url,
                "source_type": "azure_devops",
            },
            group_id="global",
        )
        episode_ids.append(ep_id)

    # Store as Learning
    learning = Learning(
        id=uuid.uuid4(),
        graphiti_ep_id=episode_ids[0] if episode_ids else "",
        original_text=content,
        scope="global",
        author_id=f"connector:devops_wiki_{config.organization}",
        author_name=f"DevOps Wiki ({wiki_name})",
        source_url=web_url,
        source_type="azure_devops",
    )

    async with async_session() as session:
        session.add(learning)
        await session.commit()
        await session.refresh(learning)

    # Update sync state (store content length as title for change detection)
    async with async_session() as session:
        if existing:
            from sqlalchemy import select as sel

            result = await session.execute(
                sel(ConnectorDocument).where(ConnectorDocument.id == existing.id)
            )
            doc = result.scalar_one()
            doc.learning_id = learning.id
            doc.title = f"{len(content)}"
            doc.last_synced = datetime.now(timezone.utc)
        else:
            doc = ConnectorDocument(
                id=uuid.uuid4(),
                connector_name=connector_name,
                external_id=external_id,
                external_url=web_url,
                title=f"{len(content)}",
                last_synced=datetime.now(timezone.utc),
                learning_id=learning.id,
            )
            session.add(doc)
        await session.commit()

    logger.info("Wiki page synced: %s (%d chunks)", page_path, len(chunks))
    return 1
