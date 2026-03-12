import asyncio
import logging
import uuid
from datetime import datetime, timezone

from src.config import settings
from src.db.database import async_session
from src.db.models import Learning
from src.graph.client import add_episode
from src.llm.client import achat
from src.llm.prompts import (
    EXTRACT_SUMMARY_PROMPT,
    EXTRACT_SUMMARY_SYSTEM,
    GRAPHITI_EXTRACTION_INSTRUCTIONS,
    TRANSLATE_PROMPT,
    TRANSLATE_SYSTEM,
)

logger = logging.getLogger(__name__)

# Delay between consecutive add_episode calls to let API rate limits settle.
# Each episode triggers many parallel LLM calls inside Graphiti, so this
# needs to be generous — especially for large documents with many chunks.
_INTER_EPISODE_DELAY = 5.0  # seconds (base delay)
_LARGE_DOC_EPISODE_DELAY = 12.0  # seconds for documents with >5 chunks

# Episodes longer than this are split into paragraphs for better extraction.
# Larger chunks = fewer episodes = fewer LLM calls per document.
# Graphiti handles 4-5K char episodes well; the LLM context window is 128K+.
_CHUNK_THRESHOLD = 4000

# When the user explicitly says "learn from <url>" pointing at DevOps/SharePoint,
# they want the content preserved faithfully.  Use a much larger chunk size and
# skip summarization so the graph captures the full detail.
_PRECISE_SOURCES = {"azure_devops", "sharepoint"}
_PRECISE_CHUNK_THRESHOLD = 10_000


def _is_english(text: str) -> bool:
    """Detect if text is English using langdetect."""
    try:
        from langdetect import detect
        return detect(text) == "en"
    except Exception:
        return True  # Assume English on detection failure


async def _translate_to_english(text: str) -> str:
    """Translate text to English if not already English. Preserves proper nouns."""
    if _is_english(text):
        return text
    try:
        logger.info("Translating non-English learning to English (%d chars)", len(text))
        result = await achat(
            prompt=TRANSLATE_PROMPT.format(text=text),
            system=TRANSLATE_SYSTEM,
            model=settings.extraction_model,
            max_tokens=4000,
            temperature=0.1,
            operation="translation",
        )
        return result.strip() if result else text
    except Exception:
        logger.warning("Translation failed, using original text", exc_info=True)
        return text


# Documents up to this size are kept in full (chunked if needed).
# Typical internal team docs (presentations, meeting notes) fall under this.
_FULL_CONTENT_THRESHOLD = 8000

# Size tiers for summarization — larger documents get more aggressive compression.
# (max_parsed_chars, max_output_tokens, description)
_SUMMARY_TIERS = [
    (15_000, 1500, "detailed"),    # 8K-15K chars: internal reports, long wiki pages
    (30_000, 1000, "standard"),    # 15K-30K chars: external presentations
    (60_000, 700, "lean"),         # 30K-60K chars: large manuals, long spec docs
    (None, 500, "aggressive"),     # 60K+ chars: datasheets, huge reference docs
]


def _summary_tier(text_len: int) -> tuple[int, str]:
    """Return (max_tokens, tier_name) based on parsed text length."""
    for threshold, tokens, name in _SUMMARY_TIERS:
        if threshold is None or text_len <= threshold:
            return tokens, name
    return 500, "aggressive"


async def summarize_for_extraction(text: str) -> str:
    """Summarize long text for efficient Graphiti extraction.

    Size-tiered: small documents (likely internal team content) are kept in
    full.  Larger documents get progressively more aggressive summarization,
    since they're typically external reference material (datasheets, vendor
    presentations) where a concise factual extract is sufficient.

    Falls back to the original text on failure — the caller's existing
    chunking logic handles the rest.
    """
    if len(text) <= _FULL_CONTENT_THRESHOLD:
        return text

    max_tokens, tier = _summary_tier(len(text))

    try:
        # Cap input to ~50K chars to avoid excessive token usage
        input_text = text[:50000]
        summary = await achat(
            prompt=EXTRACT_SUMMARY_PROMPT.format(text=input_text),
            system=EXTRACT_SUMMARY_SYSTEM,
            model=settings.scoring_model,  # flash-lite — cheap
            max_tokens=max_tokens,
            temperature=0.1,
            operation="extraction_summary",
        )
        if summary and len(summary.strip()) >= 100:
            logger.info(
                "Pre-summarized %d chars -> %d chars for extraction (%s tier)",
                len(text), len(summary), tier,
            )
            return summary.strip()
        logger.warning("Summarization produced insufficient output, using original text")
    except Exception:
        logger.warning("Summarization failed, using original text", exc_info=True)

    return text


def _split_into_chunks(text: str, max_chunk: int = _CHUNK_THRESHOLD) -> list[str]:
    """Split long text into paragraph-sized chunks for better Graphiti extraction."""
    # Split on double newlines (paragraphs), numbered lists, or markdown headers
    import re
    blocks = re.split(r"\n{2,}|\n(?=\d+\)\s)|\n(?=#+\s)", text)
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        if current_len + len(block) > max_chunk and current:
            chunks.append("\n\n".join(current))
            current = [block]
            current_len = len(block)
        else:
            current.append(block)
            current_len += len(block)
    if current:
        chunks.append("\n\n".join(current))
    return chunks if chunks else [text]


def _scope_to_group_id(scope: str, author_id: str, channel_id: str | None) -> str:
    if scope == "private":
        return f"user_{author_id}"
    elif scope == "channel" and channel_id:
        return f"channel_{channel_id}"
    return "global"


async def ingest_learning(
    text: str,
    author_id: str,
    author_name: str | None = None,
    channel_id: str | None = None,
    source_msg_ts: str | None = None,
    source_url: str | None = None,
    scope: str = "global",
    source_type: str | None = None,
) -> Learning:
    group_id = _scope_to_group_id(scope, author_id, channel_id)
    metadata = {
        "author_id": author_id,
        "author_name": author_name,
        "channel_id": channel_id,
        "source_url": source_url,
    }

    # Translate non-English content before ingestion
    text = await _translate_to_english(text)

    # For explicit URL learnings from DevOps/SharePoint, the user intentionally
    # chose this file — preserve full content.  For everything else, summarize
    # to reduce extraction cost.
    precise = source_type in _PRECISE_SOURCES and source_url
    if precise:
        logger.info("Precise source (%s) — skipping summarization, preserving full content", source_type)
        extraction_text = text
    else:
        extraction_text = await summarize_for_extraction(text)

    # Prefix content with author attribution for graph provenance
    attributed_text = extraction_text
    if author_name:
        attributed_text = f"(Shared by {author_name}): {extraction_text}"

    # Split long content into chunks for better graph extraction.
    # Precise sources get larger chunks to preserve more context per episode.
    chunk_size = _PRECISE_CHUNK_THRESHOLD if precise else _CHUNK_THRESHOLD
    chunks = _split_into_chunks(attributed_text, chunk_size) if len(attributed_text) > chunk_size else [attributed_text]

    if len(chunks) > 3:
        logger.warning(
            "Large ingestion: %d chunks (%d chars) — each triggers Graphiti extraction",
            len(chunks), len(attributed_text),
        )

    # Use the source_type as the Graphiti episode source for proper provenance
    episode_source = source_type or "slack"

    # Use longer delays for large documents to avoid sustained Gemini overload
    inter_delay = _LARGE_DOC_EPISODE_DELAY if len(chunks) > 5 else _INTER_EPISODE_DELAY

    episode_ids = []
    for chunk in chunks:
        if episode_ids:
            await asyncio.sleep(inter_delay)
        ep_id = await add_episode(
            content=chunk,
            source=episode_source,
            metadata=metadata,
            group_id=group_id,
            custom_extraction_instructions=GRAPHITI_EXTRACTION_INSTRUCTIONS,
        )
        episode_ids.append(ep_id)
        logger.info("Graphiti episode created: %s (group: %s, chunk %d/%d)",
                     ep_id, group_id, len(episode_ids), len(chunks))

    kwargs = dict(
        id=uuid.uuid4(),
        graphiti_ep_id=",".join(episode_ids),
        original_text=text,
        scope=scope,
        channel_id=channel_id,
        author_id=author_id,
        author_name=author_name,
        source_msg_ts=source_msg_ts,
        source_url=source_url,
    )
    if source_type:
        kwargs["source_type"] = source_type
    learning = Learning(**kwargs)

    async with async_session() as session:
        session.add(learning)
        await session.commit()
        await session.refresh(learning)

    logger.info("Learning stored in PostgreSQL: %s (%d episodes)", learning.id, len(episode_ids))
    return learning


async def ingest_messages(
    messages: list[str],
    author_id: str,
    author_name: str | None = None,
    channel_id: str | None = None,
    source_msg_ts: str | None = None,
    source_url: str | None = None,
    scope: str = "global",
) -> Learning:
    """Ingest multiple messages as separate Graphiti episodes, one PostgreSQL learning."""
    group_id = _scope_to_group_id(scope, author_id, channel_id)
    metadata = {
        "author_id": author_id,
        "author_name": author_name,
        "channel_id": channel_id,
        "source_url": source_url,
    }

    # Translate non-English messages before ingestion
    messages = [await _translate_to_english(msg) for msg in messages]

    episode_ids = []
    for i, msg in enumerate(messages, 1):
        if episode_ids:
            await asyncio.sleep(_INTER_EPISODE_DELAY)
        ep_id = await add_episode(
            content=msg,
            source="slack",
            metadata=metadata,
            group_id=group_id,
            custom_extraction_instructions=GRAPHITI_EXTRACTION_INSTRUCTIONS,
        )
        episode_ids.append(ep_id)
        logger.info("Graphiti episode %d/%d created: %s", i, len(messages), ep_id)

    combined_text = "\n".join(messages)
    learning = Learning(
        id=uuid.uuid4(),
        graphiti_ep_id=",".join(episode_ids) if episode_ids else "",
        original_text=combined_text,
        scope=scope,
        channel_id=channel_id,
        author_id=author_id,
        author_name=author_name,
        source_msg_ts=source_msg_ts,
        source_url=source_url,
    )

    async with async_session() as session:
        session.add(learning)
        await session.commit()
        await session.refresh(learning)

    logger.info("Thread learning stored: %s (%d episodes)", learning.id, len(episode_ids))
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
