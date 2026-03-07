"""Periodic sync of Azure DevOps Git repository documentation into the knowledge graph."""

import asyncio
import fnmatch
import hashlib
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

_INTER_EPISODE_DELAY = 10.0
_INTER_FILE_DELAY = 15.0
_BACKOFF_BASE = 10.0
_BACKOFF_MAX = 320.0
_CHUNK_THRESHOLD = 1500
_MIN_TEXT_LENGTH = 50


def _matches_patterns(path: str, patterns: list[str]) -> bool:
    """Check if a file path matches any of the glob patterns."""
    filename = path.rsplit("/", 1)[-1] if "/" in path else path
    return any(fnmatch.fnmatch(filename, pat) for pat in patterns)


async def sync_repos(config: DevOpsConfig, client: DevOpsClient) -> int:
    """Sync documentation files from configured Git repositories."""
    if not config.sync_repos:
        return 0

    synced = 0
    skipped = 0
    error_count = 0
    consecutive_rate_limits = 0

    for repo_spec in config.sync_repos:
        # Parse "project/repoName"
        if "/" not in repo_spec:
            logger.warning("Invalid repo spec '%s' — expected 'project/repoName'", repo_spec)
            continue

        project, repo_name = repo_spec.split("/", 1)

        # Resolve project alias to real name
        resolved = config.resolve_project(project)
        if not resolved:
            # Try as-is (might be the real project name already)
            resolved = project

        try:
            items = await client.list_repo_items(resolved, repo_name)
        except Exception:
            logger.exception("Failed to list items in repo %s/%s", resolved, repo_name)
            continue

        # Filter to files matching the configured patterns
        doc_files = [
            item for item in items
            if not item.get("isFolder", False)
            and _matches_patterns(item.get("path", ""), config.repo_file_patterns)
        ]

        logger.info(
            "Syncing repo '%s/%s': %d doc files (of %d total items)",
            resolved, repo_name, len(doc_files), len(items),
        )

        for idx, item in enumerate(doc_files, 1):
            try:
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
                        await asyncio.sleep(_INTER_FILE_DELAY)

                count = await _sync_repo_file(
                    config, client, resolved, repo_name, item
                )
                if count:
                    synced += count
                    consecutive_rate_limits = 0
                else:
                    skipped += 1

                if synced > 0 and (synced % 10 == 0 or synced == 1):
                    logger.info(
                        "Repo sync progress: %d synced, %d skipped, %d errors (file %d/%d)",
                        synced, skipped, error_count, idx, len(doc_files),
                    )

            except Exception as e:
                error_count += 1
                err_str = str(e)
                is_rate_limit = "rate" in err_str.lower() or "429" in err_str
                is_auth_error = "401" in err_str or "403" in err_str

                if is_auth_error:
                    logger.error(
                        "Auth error syncing repo file '%s' — aborting: %s",
                        item.get("path"), err_str[:200],
                    )
                    break
                elif is_rate_limit:
                    consecutive_rate_limits += 1
                    logger.warning(
                        "Rate limited on repo file '%s' (consecutive: %d)",
                        item.get("path"), consecutive_rate_limits,
                    )
                else:
                    logger.exception(
                        "Failed to sync repo file %s in %s/%s",
                        item.get("path"), resolved, repo_name,
                    )

                if error_count >= 5 and error_count % 5 == 0:
                    pause = min(error_count * 10, 300)
                    logger.warning("Hit %d errors — pausing %ds", error_count, pause)
                    await asyncio.sleep(pause)

    logger.info(
        "Repo sync complete: %d synced, %d skipped, %d errors",
        synced, skipped, error_count,
    )
    return synced


async def _sync_repo_file(
    config: DevOpsConfig,
    client: DevOpsClient,
    project: str,
    repo_name: str,
    item: dict,
) -> int:
    """Sync a single repository file. Returns 1 if synced, 0 if skipped."""
    file_path = item.get("path", "")
    connector_name = f"devops_repo_{config.organization}"
    external_id = f"{project}/{repo_name}{file_path}"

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

    # Get file content
    content = await client.get_repo_file_content(project, repo_name, file_path)
    if len(content.strip()) < _MIN_TEXT_LENGTH:
        return 0

    # Compare content hash to detect changes
    content_hash = hashlib.sha256(content.encode()).hexdigest()[:16]
    if existing and existing.title == content_hash:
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

    # Build web URL for the file
    web_url = (
        f"https://dev.azure.com/{config.organization}/{project}"
        f"/_git/{repo_name}?path={file_path}"
    )

    # Derive a display name from the file path
    file_display = file_path.lstrip("/")

    # Ingest into Graphiti
    attributed = f"(From Git repo {repo_name} — {file_display}): {content}"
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
            source="azure_devops_repo",
            metadata={
                "author_name": f"{repo_name}/{file_display}",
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
        author_id=f"connector:devops_repo_{config.organization}",
        author_name=f"{repo_name}/{file_display}",
        source_url=web_url,
        source_type="azure_devops",
    )

    async with async_session() as session:
        session.add(learning)
        await session.commit()
        await session.refresh(learning)

    # Update sync state
    async with async_session() as session:
        if existing:
            result = await session.execute(
                select(ConnectorDocument).where(ConnectorDocument.id == existing.id)
            )
            doc = result.scalar_one()
            doc.learning_id = learning.id
            doc.title = content_hash
            doc.last_synced = datetime.now(timezone.utc)
        else:
            doc = ConnectorDocument(
                id=uuid.uuid4(),
                connector_name=connector_name,
                external_id=external_id,
                external_url=web_url,
                title=content_hash,
                last_synced=datetime.now(timezone.utc),
                learning_id=learning.id,
            )
            session.add(doc)
        await session.commit()

    logger.info("Repo file synced: %s/%s%s (%d chunks)", project, repo_name, file_path, len(chunks))
    return 1
