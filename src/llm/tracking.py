"""Token usage recording helpers."""

import logging
import uuid

from src.db.database import async_session
from src.db.models import TokenUsage

logger = logging.getLogger(__name__)


async def record_usage(operation: str, response) -> None:
    """Record token usage from an LLMResponse to the database."""
    try:
        async with async_session() as session:
            session.add(TokenUsage(
                id=uuid.uuid4(),
                operation=operation,
                model=getattr(response, "model", "") or "",
                input_tokens=getattr(response, "input_tokens", 0) or 0,
                output_tokens=getattr(response, "output_tokens", 0) or 0,
                cached_tokens=getattr(response, "cached_tokens", 0) or 0,
            ))
            await session.commit()
    except Exception:
        logger.debug("Failed to record token usage for %s", operation, exc_info=True)


def record_usage_sync(operation: str, response) -> None:
    """Sync wrapper for record_usage via the shared event loop."""
    try:
        from src.async_loop import run_async
        run_async(record_usage(operation, response))
    except Exception:
        logger.debug("Failed to record token usage (sync) for %s", operation, exc_info=True)
