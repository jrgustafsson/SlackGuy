import asyncio
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update

from src.db.database import async_session
from src.db.models import Learning
from src.knowledge.ingestion import ingest_learning

logger = logging.getLogger(__name__)


async def get_learning(learning_id: uuid.UUID) -> Learning | None:
    async with async_session() as session:
        result = await session.execute(
            select(Learning).where(Learning.id == learning_id, Learning.is_deleted == False)
        )
        return result.scalar_one_or_none()


async def resolve_learning_id(id_prefix: str) -> uuid.UUID | None:
    """Resolve a full or short (prefix) learning ID to a full UUID.

    Accepts both full UUIDs and short prefixes (e.g. first 8 chars).
    Returns None if no unique match is found.
    """
    # Try full UUID first
    try:
        return uuid.UUID(id_prefix)
    except ValueError:
        pass

    # Short prefix — search by cast(id as text) LIKE 'prefix%'
    from sqlalchemy import cast, String
    async with async_session() as session:
        result = await session.execute(
            select(Learning.id)
            .where(Learning.is_deleted.is_(False))
            .where(cast(Learning.id, String).startswith(id_prefix.lower()))
            .limit(2)
        )
        rows = result.scalars().all()
        if len(rows) == 1:
            return rows[0]
        return None


async def list_learnings(
    author_id: str | None = None,
    channel_id: str | None = None,
    search_text: str | None = None,
    scope: str | None = None,
    source_type: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> list[Learning]:
    async with async_session() as session:
        stmt = select(Learning).where(Learning.is_deleted == False)
        if author_id:
            stmt = stmt.where(Learning.author_id == author_id)
        if channel_id:
            stmt = stmt.where(Learning.channel_id == channel_id)
        if search_text:
            stmt = stmt.where(Learning.original_text.ilike(f"%{search_text}%"))
        if scope:
            stmt = stmt.where(Learning.scope == scope)
        if source_type:
            stmt = stmt.where(Learning.source_type == source_type)
        stmt = stmt.order_by(Learning.created_at.desc()).limit(limit).offset(offset)
        result = await session.execute(stmt)
        return list(result.scalars().all())


async def update_learning(
    learning_id: uuid.UUID,
    new_text: str,
    author_id: str,
    author_name: str | None = None,
) -> Learning | None:
    old = await get_learning(learning_id)
    if old is None:
        return None
    if old.author_id != author_id:
        return None

    await soft_delete_learning(learning_id, author_id)

    new_learning = await ingest_learning(
        text=new_text,
        author_id=author_id,
        author_name=author_name or old.author_name,
        channel_id=old.channel_id,
        scope=old.scope,
    )
    return new_learning


async def soft_delete_learning(learning_id: uuid.UUID, author_id: str) -> bool:
    async with async_session() as session:
        result = await session.execute(
            select(Learning).where(
                Learning.id == learning_id,
                Learning.is_deleted == False,
                Learning.author_id == author_id,
            )
        )
        learning = result.scalar_one_or_none()
        if learning is None:
            return False
        learning.is_deleted = True
        learning.updated_at = datetime.now(timezone.utc)
        await session.commit()
        return True


async def count_learnings(
    author_id: str | None = None,
    since: datetime | None = None,
    scope: str | None = None,
    source_type: str | None = None,
) -> int:
    async with async_session() as session:
        from sqlalchemy import func

        stmt = select(func.count(Learning.id)).where(Learning.is_deleted == False)
        if author_id:
            stmt = stmt.where(Learning.author_id == author_id)
        if since:
            stmt = stmt.where(Learning.created_at >= since)
        if scope:
            stmt = stmt.where(Learning.scope == scope)
        if source_type:
            stmt = stmt.where(Learning.source_type == source_type)
        result = await session.execute(stmt)
        return result.scalar_one()


# Sync wrappers for use from Slack handlers (which run in threads)
def list_learnings_sync(**kwargs) -> list[Learning]:
    from src.async_loop import run_async
    return run_async(list_learnings(**kwargs))


def update_learning_sync(**kwargs) -> Learning | None:
    from src.async_loop import run_async
    return run_async(update_learning(**kwargs))


def soft_delete_learning_sync(learning_id: uuid.UUID, author_id: str) -> bool:
    from src.async_loop import run_async
    return run_async(soft_delete_learning(learning_id, author_id))
