import logging
import uuid
from datetime import datetime, timezone

from src.db.database import async_session
from src.db.models import Learning
from src.graph.client import add_episode

logger = logging.getLogger(__name__)


async def ingest_learning(
    text: str,
    author_id: str,
    author_name: str | None = None,
    channel_id: str | None = None,
    source_msg_ts: str | None = None,
    scope: str = "global",
) -> Learning:
    # Map scope to a Graphiti group_id for isolation
    if scope == "private":
        group_id = f"user_{author_id}"
    elif scope == "channel" and channel_id:
        group_id = f"channel_{channel_id}"
    else:
        group_id = "global"

    graphiti_ep_id = await add_episode(
        content=text,
        source="slack",
        metadata={
            "author_id": author_id,
            "author_name": author_name,
            "channel_id": channel_id,
        },
        group_id=group_id,
    )
    logger.info("Graphiti episode created: %s (group: %s)", graphiti_ep_id, group_id)

    learning = Learning(
        id=uuid.uuid4(),
        graphiti_ep_id=graphiti_ep_id,
        original_text=text,
        scope=scope,
        channel_id=channel_id,
        author_id=author_id,
        author_name=author_name,
        source_msg_ts=source_msg_ts,
    )

    async with async_session() as session:
        session.add(learning)
        await session.commit()
        await session.refresh(learning)

    logger.info("Learning stored in PostgreSQL: %s", learning.id)
    return learning


def ingest_learning_sync(
    text: str,
    author_id: str,
    author_name: str | None = None,
    channel_id: str | None = None,
    source_msg_ts: str | None = None,
    scope: str = "global",
) -> Learning:
    from src.async_loop import run_async
    return run_async(
        ingest_learning(text, author_id, author_name, channel_id, source_msg_ts, scope)
    )
