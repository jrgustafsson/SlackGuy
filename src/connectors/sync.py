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
from src.graph.client import add_episode, remove_episodes
from src.knowledge.ingestion import _split_into_chunks, _scope_to_group_id, summarize_for_extraction

logger = logging.getLogger(__name__)

def _is_transient(e: Exception) -> bool:
    """Check if an error (or its cause chain) is transient and worth retrying.

    Graphiti's Gemini client wraps 503 errors into bare ``Exception``, so we
    must walk the ``__cause__`` chain to find the original ServerError.
    """
    current: BaseException | None = e
    while current is not None:
        err = str(current).lower()
        if "rate" in err or "429" in str(current) or "503" in str(current) or "unavailable" in err:
            return True
        type_name = type(current).__name__.lower()
        if "servererror" in type_name or "ratelimit" in type_name:
            return True
        current = getattr(current, "__cause__", None) or getattr(current, "__context__", None)
    return False


# Delay between episode ingestions (chunks within a document).
# Each episode triggers multiple LLM calls inside Graphiti (entity extraction,
# edge dedup, summaries), so this needs to be generous.
_INTER_EPISODE_DELAY = 10.0

# Delay between documents to avoid sustained API pressure
_INTER_DOCUMENT_DELAY = 15.0

# Exponential backoff for rate limits: BASE * 2^consecutive_hits
# Sequence: 10, 20, 40, 80, 160, 320 (capped)
_BACKOFF_BASE = 10.0
_BACKOFF_MAX = 320.0

# Minimum text length to be worth ingesting
_MIN_TEXT_LENGTH = 50

# Maximum characters per chunk for Graphiti episodes.
# Larger chunks = fewer episodes = fewer LLM calls per document.
# Graphiti handles 4-5K char episodes well; the LLM context window is 128K+.
_CHUNK_THRESHOLD = 4000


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
    learning_id: uuid.UUID | None = None,
    sync_status: str = "synced",
    error_message: str | None = None,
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
            existing.title = doc.title
            existing.external_url = doc.web_url
            existing.sync_status = sync_status
            existing.error_message = error_message
            if learning_id is not None:
                existing.learning_id = learning_id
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
                sync_status=sync_status,
                error_message=error_message,
            )
            session.add(cd)

        await session.commit()


async def _cleanup_old_learning(learning_id: uuid.UUID, doc_title: str) -> None:
    """Soft-delete a Learning and remove its episodes from the Graphiti graph.

    Called when a document has been updated and we need to replace the old data.
    Episode removal failures are logged but never block re-ingestion.
    """
    from sqlalchemy import select

    async with async_session() as session:
        result = await session.execute(
            select(Learning).where(Learning.id == learning_id)
        )
        old_learning = result.scalar_one_or_none()
        if not old_learning:
            return

        # Remove old episodes from Neo4j graph
        old_ep_ids = [
            ep.strip() for ep in (old_learning.graphiti_ep_id or "").split(",")
            if ep.strip()
        ]
        if old_ep_ids:
            try:
                removed = await remove_episodes(old_ep_ids)
                logger.info(
                    "Cleaned up %d/%d old episodes for '%s'",
                    removed, len(old_ep_ids), doc_title,
                )
            except Exception:
                logger.warning(
                    "Episode cleanup failed for '%s' — old facts may persist",
                    doc_title, exc_info=True,
                )

        old_learning.is_deleted = True
        await session.commit()


async def _ingest_document(
    text: str,
    doc: DocumentInfo,
    config: ConnectorConfig,
) -> Learning:
    """Ingest parsed document text into Graphiti + PostgreSQL Learning.

    Returns the Learning record. Raises on rate-limit so the caller can
    apply a cooldown before the next document.
    """
    group_id = _scope_to_group_id(config.scope, "connector", None)
    metadata = {
        "author_name": doc.modified_by or config.display_name,
        "source_url": doc.web_url,
        "source_type": config.type,
        "document_title": doc.title,
    }

    # Pre-summarize long documents to reduce Graphiti extraction cost
    extraction_text = await summarize_for_extraction(text)

    # Prefix content with document attribution
    attributed_text = f"(From {config.display_name} — {doc.title}): {extraction_text}"

    chunks = (
        _split_into_chunks(attributed_text)
        if len(attributed_text) > _CHUNK_THRESHOLD
        else [attributed_text]
    )

    episode_ids = []
    for i, chunk in enumerate(chunks):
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
        graphiti_ep_id=",".join(episode_ids) if episode_ids else "",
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
    skipped_count = 0
    error_count = 0
    consecutive_rate_limits = 0

    total = len(documents)
    logger.info("Connector '%s': %d documents to process", config.name, total)

    for idx, doc in enumerate(documents, 1):
        try:
            # Skip if already processed (synced or failed) and not modified
            existing = synced_docs.get(doc.external_id)
            if existing and existing.last_modified == doc.modified_at:
                if existing.sync_status == "failed":
                    logger.debug(
                        "Skipping previously failed doc '%s': %s",
                        doc.title, existing.error_message or "unknown error",
                    )
                skipped_count += 1
                continue

            # Throttle between documents — exponential if we've been rate-limited
            if synced_count > 0 or consecutive_rate_limits > 0:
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
                    await asyncio.sleep(_INTER_DOCUMENT_DELAY)

            # If document was updated, clean up old episodes and soft-delete the learning
            if existing and existing.learning_id:
                await _cleanup_old_learning(existing.learning_id, doc.title)

            # Download and parse
            logger.info(
                "Processing doc %d/%d: '%s' (%s, %d bytes, url=%s)",
                idx, total, doc.title, doc.file_extension, doc.size_bytes, doc.web_url,
            )
            raw = await connector.download_document(doc)
            text = parse_document(raw, doc.file_extension)

            if len(text.strip()) < _MIN_TEXT_LENGTH:
                msg = f"Insufficient text after parsing ({len(text.strip())} chars)"
                logger.info("Skipping '%s' — %s", doc.title, msg)
                await _upsert_connector_doc(
                    config.name, doc, sync_status="failed", error_message=msg,
                )
                skipped_count += 1
                continue

            # Skip re-ingesting the bot's own unchanged published documents
            try:
                from src.knowledge.publish import is_bot_published_document
                bot_hash = await is_bot_published_document(doc.web_url, doc.external_id)
                if bot_hash is not None:
                    import hashlib as _hl
                    current_hash = _hl.sha256(text.encode()).hexdigest()[:16]
                    if current_hash == bot_hash:
                        logger.info(
                            "Skipping bot-published doc '%s' — content unchanged",
                            doc.title,
                        )
                        await _upsert_connector_doc(
                            config.name, doc, sync_status="synced", error_message=None,
                        )
                        skipped_count += 1
                        continue
                    logger.info(
                        "Bot-published doc '%s' was edited — re-ingesting", doc.title,
                    )
            except Exception:
                logger.debug("Published doc check failed, proceeding with normal ingestion")

            # Ingest into Graphiti + PostgreSQL
            learning = await _ingest_document(text, doc, config)
            logger.info(
                "Ingested '%s' -> learning %s (source_url=%s)",
                doc.title, learning.id, doc.web_url,
            )

            # Track sync state
            await _upsert_connector_doc(
                config.name, doc, learning.id,
                sync_status="synced", error_message=None,
            )
            synced_count += 1
            consecutive_rate_limits = 0  # Reset on success

            # Progress logging
            if synced_count % 10 == 0 or synced_count == 1:
                logger.info(
                    "Connector '%s' progress: %d/%d synced, %d skipped, %d errors (doc %d/%d)",
                    config.name, synced_count, total, skipped_count, error_count, idx, total,
                )

        except Exception as e:
            error_count += 1
            err_str = str(e)
            is_transient = _is_transient(e)
            is_auth_error = "401" in err_str or "403" in err_str

            if is_auth_error:
                logger.error(
                    "Auth error syncing '%s' — aborting sync (check API permissions): %s",
                    doc.title, err_str[:200],
                )
                break
            elif is_transient:
                consecutive_rate_limits += 1
                logger.warning(
                    "Transient error on document '%s' (consecutive: %d): %s",
                    doc.title, consecutive_rate_limits, err_str[:120],
                )
                # Record transient failures too — prevents expensive reprocessing
                # on every restart. Will be retried when the file is modified.
                try:
                    await _upsert_connector_doc(
                        config.name, doc,
                        sync_status="failed",
                        error_message=f"transient: {err_str[:480]}",
                    )
                except Exception:
                    logger.debug("Failed to record sync failure", exc_info=True)
            else:
                logger.exception("Failed to sync document '%s'", doc.title)
                # Record failure so we don't retry until the document changes
                try:
                    await _upsert_connector_doc(
                        config.name, doc,
                        sync_status="failed",
                        error_message=err_str[:500],
                    )
                except Exception:
                    logger.debug("Failed to record sync failure", exc_info=True)

            # After many consecutive errors, pause to avoid hammering a broken API
            if error_count >= 5 and error_count % 5 == 0:
                pause = min(error_count * 10, 300)
                logger.warning(
                    "Hit %d errors — pausing %ds before continuing", error_count, pause
                )
                await asyncio.sleep(pause)

    await connector.close()
    logger.info(
        "Connector '%s' sync complete: %d synced, %d skipped (unchanged), %d errors, %d total",
        config.name, synced_count, skipped_count, error_count, total,
    )
    return synced_count


async def sync_all_connectors(configs: list[ConnectorConfig]) -> dict[str, int]:
    """Sync all configured connectors sequentially. Returns {name: count} map."""
    results = {}
    for config in configs:
        count = await sync_connector(config)
        results[config.name] = count
    return results


async def sync_publish_drive() -> int:
    """Sync the dedicated publish drive — ingest all .md files.

    Scans the entire drive recursively, ingests new/changed markdown files,
    and skips bot-published documents whose content hasn't changed.
    """
    from src.config import settings
    from src.connectors import get_configs

    drive_id = settings.publish_drive_id
    if not drive_id:
        return 0

    # Find a SharePoint connector to borrow credentials from
    configs = get_configs()
    sp_configs = [c for c in configs if c.type == "sharepoint"]
    if not sp_configs:
        logger.warning("Publish drive sync: no SharePoint connector configured")
        return 0

    config = sp_configs[0]
    connector = SharePointConnector(config)
    await connector.authenticate()

    try:
        items = await connector.list_drive_items_flat(drive_id)
    except Exception:
        logger.exception("Publish drive sync: failed to list drive items")
        await connector.close()
        return 0

    # Filter to .md files only
    md_items = [
        item for item in items
        if item.get("name", "").lower().endswith(".md") and "file" in item
    ]

    if not md_items:
        logger.info("Publish drive sync: no .md files found")
        await connector.close()
        return 0

    logger.info("Publish drive sync: found %d .md files", len(md_items))

    connector_name = f"publish_drive"
    synced = 0

    for item in md_items:
        doc = DocumentInfo(
            external_id=item["id"],
            title=item.get("name", ""),
            web_url=item.get("webUrl", ""),
            modified_at=item.get("lastModifiedDateTime", ""),
            modified_by=item.get("lastModifiedBy", {}).get("user", {}).get("displayName", ""),
            size_bytes=item.get("size", 0),
            file_extension=".md",
        )

        # Check if already synced with same modification time
        from sqlalchemy import select as sa_select

        async with async_session() as session:
            result = await session.execute(
                sa_select(ConnectorDocument).where(
                    ConnectorDocument.connector_name == connector_name,
                    ConnectorDocument.external_id == doc.external_id,
                )
            )
            existing = result.scalar_one_or_none()

        if existing and existing.last_modified == doc.modified_at:
            continue

        try:
            # Download the file
            url = f"https://graph.microsoft.com/v1.0/drives/{drive_id}/items/{doc.external_id}/content"
            client = connector._get_client()
            resp = await client.get(url, follow_redirects=True)
            resp.raise_for_status()
            text = resp.content.decode("utf-8", errors="replace")

            if len(text.strip()) < _MIN_TEXT_LENGTH:
                continue

            # Check if this is bot's own unchanged publish
            try:
                from src.knowledge.publish import is_bot_published_document
                import hashlib as _hl

                bot_hash = await is_bot_published_document(doc.web_url, doc.external_id)
                if bot_hash is not None:
                    current_hash = _hl.sha256(text.encode()).hexdigest()[:16]
                    if current_hash == bot_hash:
                        logger.debug(
                            "Publish drive sync: skipping bot-published '%s' — unchanged",
                            doc.title,
                        )
                        await _upsert_connector_doc(
                            connector_name, doc, sync_status="synced", error_message=None,
                        )
                        continue
                    logger.info(
                        "Publish drive sync: '%s' was edited — ingesting", doc.title,
                    )
            except Exception:
                logger.debug("Published doc check failed, proceeding with ingestion")

            # Clean up old episodes and soft-delete old learning if re-syncing
            if existing and existing.learning_id:
                await _cleanup_old_learning(existing.learning_id, doc.title)

            # Ingest
            learning = await _ingest_document(text, doc, config)
            await _upsert_connector_doc(
                connector_name, doc, learning.id,
                sync_status="synced", error_message=None,
            )
            synced += 1
            logger.info(
                "Publish drive sync: ingested '%s' -> learning %s", doc.title, learning.id,
            )

        except Exception:
            logger.exception("Publish drive sync: failed to process '%s'", doc.title)

    await connector.close()
    logger.info("Publish drive sync complete: %d files ingested", synced)
    return synced
