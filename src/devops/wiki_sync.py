"""Periodic sync of Azure DevOps wiki pages into the knowledge graph."""

import asyncio
import hashlib
import logging
import uuid
from datetime import datetime, timezone

from src.db.database import async_session
from src.db.models import ConnectorDocument, Learning
from src.devops.client import DevOpsClient
from src.devops.config import DevOpsConfig
from src.graph.client import add_episode
from src.knowledge.ingestion import _split_into_chunks, summarize_for_extraction

logger = logging.getLogger(__name__)

_INTER_EPISODE_DELAY = 10.0
_INTER_PAGE_DELAY = 15.0
_BACKOFF_BASE = 10.0
_BACKOFF_MAX = 320.0
_CHUNK_THRESHOLD = 4000
_MIN_TEXT_LENGTH = 50


def _is_transient(e: Exception) -> bool:
    """Check if an error is transient (rate limit, 503) and worth retrying."""
    err = str(e).lower()
    return "rate" in err or "429" in str(e) or "503" in str(e) or "unavailable" in err


async def sync_wiki(config: DevOpsConfig, client: DevOpsClient) -> int:
    """Sync all wiki pages from all projects into the knowledge graph."""
    synced = 0
    skipped = 0
    error_count = 0
    consecutive_rate_limits = 0
    _reauth_attempted = False

    for project in config.projects:
        try:
            wikis = await client.list_wikis(project)
        except Exception:
            logger.exception("Failed to list wikis for project %s", project)
            continue

        for wiki in wikis:
            wiki_id = wiki.get("id", "")
            wiki_name = wiki.get("name", "")

            try:
                pages = await client.get_wiki_pages(project, wiki_id)
            except Exception:
                logger.exception("Failed to list wiki pages for %s/%s", project, wiki_name)
                continue

            logger.info(
                "Syncing wiki '%s' in project '%s' (%d pages)",
                wiki_name, project, len(pages),
            )

            for idx, page in enumerate(pages, 1):
                try:
                    # Throttle between pages — exponential if we've been rate-limited
                    if synced > 0 or consecutive_rate_limits > 0:
                        if consecutive_rate_limits > 0:
                            delay = min(
                                _BACKOFF_BASE * (2 ** (consecutive_rate_limits - 1)),
                                _BACKOFF_MAX,
                            )
                            logger.info(
                                "Exponential backoff: %.0fs (consecutive rate limits: %d)",
                                delay, consecutive_rate_limits,
                            )
                            await asyncio.sleep(delay)
                        else:
                            await asyncio.sleep(_INTER_PAGE_DELAY)

                    count = await _sync_wiki_page(
                        config, client, project, wiki_id, wiki_name, page
                    )
                    if count:
                        synced += count
                        consecutive_rate_limits = 0  # Reset on success
                    else:
                        skipped += 1

                    if synced > 0 and (synced % 10 == 0 or synced == 1):
                        logger.info(
                            "Wiki sync progress: %d synced, %d skipped, %d errors (page %d/%d)",
                            synced, skipped, error_count, idx, len(pages),
                        )

                except Exception as e:
                    error_count += 1
                    err_str = str(e)
                    is_transient = _is_transient(e)
                    is_auth_error = (
                        "401" in err_str or "403" in err_str
                        or "auth redirect" in err_str.lower()
                        or ("302" in err_str and "_signin" in err_str)
                    )

                    if is_auth_error:
                        if not _reauth_attempted:
                            _reauth_attempted = True
                            logger.warning(
                                "Auth error on wiki page '%s' — re-authenticating: %s",
                                page.get("path"), err_str[:200],
                            )
                            try:
                                await client.authenticate()
                                continue  # retry with fresh token
                            except Exception as reauth_err:
                                logger.error("Re-authentication failed: %s", reauth_err)
                        logger.error(
                            "Auth error syncing wiki page '%s' — aborting: %s",
                            page.get("path"), err_str[:200],
                        )
                        break
                    elif is_transient:
                        consecutive_rate_limits += 1
                        logger.warning(
                            "Transient error on wiki page '%s' (consecutive: %d): %s",
                            page.get("path"), consecutive_rate_limits, err_str[:120],
                        )
                    else:
                        logger.exception(
                            "Failed to sync wiki page %s in %s/%s",
                            page.get("path"), project, wiki_name,
                        )

                    if error_count >= 5 and error_count % 5 == 0:
                        pause = min(error_count * 10, 300)
                        logger.warning(
                            "Hit %d errors — pausing %ds", error_count, pause
                        )
                        await asyncio.sleep(pause)

    logger.info(
        "Wiki sync complete: %d synced, %d skipped, %d errors",
        synced, skipped, error_count,
    )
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

    # Compare content hash to detect changes (title field stores the hash)
    content_hash = hashlib.sha256(content.encode()).hexdigest()[:16]
    if existing and existing.title == content_hash:
        if existing.sync_status == "failed":
            logger.debug(
                "Skipping previously failed wiki page '%s': %s",
                page_path, existing.error_message or "unknown error",
            )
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

    # Pre-summarize long pages to reduce Graphiti extraction cost
    extraction_content = await summarize_for_extraction(content)

    # Ingest into Graphiti
    attributed = f"(From Azure DevOps Wiki — {wiki_name}{page_path}): {extraction_content}"
    chunks = (
        _split_into_chunks(attributed)
        if len(attributed) > _CHUNK_THRESHOLD
        else [attributed]
    )

    try:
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
            graphiti_ep_id=",".join(episode_ids) if episode_ids else "",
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
    except Exception as e:
        # Record failure with content hash so we skip until content changes.
        # Record transient errors too — prevents expensive reprocessing on restart.
        err_str = str(e)
        prefix = "transient: " if _is_transient(e) else ""
        await _upsert_wiki_doc(
            connector_name, external_id, web_url, content_hash,
            sync_status="failed", error_message=f"{prefix}{err_str[:490]}",
        )
        raise

    # Update sync state
    await _upsert_wiki_doc(
        connector_name, external_id, web_url, content_hash,
        learning_id=learning.id, sync_status="synced",
    )

    logger.info("Wiki page synced: %s (%d chunks)", page_path, len(chunks))
    return 1


async def _upsert_wiki_doc(
    connector_name: str,
    external_id: str,
    external_url: str,
    content_hash: str,
    learning_id: uuid.UUID | None = None,
    sync_status: str = "synced",
    error_message: str | None = None,
) -> None:
    """Create or update a ConnectorDocument for a wiki page."""
    from sqlalchemy import select

    async with async_session() as session:
        result = await session.execute(
            select(ConnectorDocument).where(
                ConnectorDocument.connector_name == connector_name,
                ConnectorDocument.external_id == external_id,
            )
        )
        existing = result.scalar_one_or_none()

        if existing:
            existing.title = content_hash
            existing.last_synced = datetime.now(timezone.utc)
            existing.sync_status = sync_status
            existing.error_message = error_message
            if learning_id is not None:
                existing.learning_id = learning_id
        else:
            doc = ConnectorDocument(
                id=uuid.uuid4(),
                connector_name=connector_name,
                external_id=external_id,
                external_url=external_url,
                title=content_hash,
                last_synced=datetime.now(timezone.utc),
                learning_id=learning_id,
                sync_status=sync_status,
                error_message=error_message,
            )
            session.add(doc)
        await session.commit()
