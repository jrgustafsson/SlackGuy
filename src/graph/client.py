import asyncio
import logging
from datetime import datetime, timezone

from graphiti_core import Graphiti
from graphiti_core.cross_encoder.client import CrossEncoderClient
from graphiti_core.embedder.voyage import VoyageAIEmbedder, VoyageAIEmbedderConfig
from graphiti_core.llm_client.config import LLMConfig
from graphiti_core.search.search_config import (
    EdgeReranker,
    EdgeSearchConfig,
    EdgeSearchMethod,
    NodeReranker,
    NodeSearchConfig,
    NodeSearchMethod,
    SearchConfig,
)
from neo4j import AsyncGraphDatabase

from src.config import settings

logger = logging.getLogger(__name__)

# Serialize add_episode calls — each one fires many concurrent LLM/embedding
# requests internally, so overlapping episodes quickly hits API rate limits.
_episode_semaphore = asyncio.Semaphore(1)

# Global cooldown between consecutive add_episode calls (seconds).
# Graphiti fires many parallel LLM calls per episode; this gap lets the
# per-minute token budget recover before the next episode starts.
_EPISODE_COOLDOWN = 8.0

# Retry settings for rate-limited add_episode calls
_MAX_RETRIES = 7
_BASE_DELAY = 5.0  # seconds, doubles each retry (5, 10, 20, 40, 80, 160, 320)


class TextOverlapCrossEncoder(CrossEncoderClient):
    """Lightweight cross-encoder that ranks by keyword overlap with the query."""

    async def rank(self, query: str, passages: list[str]) -> list[tuple[str, float]]:
        query_terms = set(query.lower().split())
        scored = []
        for passage in passages:
            passage_terms = set(passage.lower().split())
            if not query_terms:
                scored.append((passage, 0.5))
                continue
            overlap = len(query_terms & passage_terms) / len(query_terms)
            scored.append((passage, overlap))
        return scored


def _is_transient_error(e: Exception) -> bool:
    """Check if an error (or its cause chain) is transient and worth retrying.

    Graphiti's Gemini client wraps 503 errors into bare ``Exception`` via
    ``raise Exception from e``, so ``str(e)`` is empty.  We must walk the
    ``__cause__`` chain to find the original ServerError.
    """
    current: BaseException | None = e
    while current is not None:
        err = str(current).lower()
        if "rate" in err or "429" in str(current) or "503" in str(current) or "unavailable" in err:
            return True
        # Also check the type name (e.g. google.genai.errors.ServerError)
        type_name = type(current).__name__.lower()
        if "servererror" in type_name or "ratelimit" in type_name:
            return True
        current = getattr(current, "__cause__", None) or getattr(current, "__context__", None)
    return False


_graphiti: Graphiti | None = None
_driver = None


async def init_neo4j_driver():
    """Initialize only the Neo4j driver (for read-only web dashboard use)."""
    global _driver
    if _driver is not None:
        return _driver
    _driver = AsyncGraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_user, settings.neo4j_password),
    )
    logger.info("Neo4j driver initialized (read-only mode).")
    return _driver


async def init_graphiti() -> Graphiti:
    global _graphiti, _driver
    _driver = AsyncGraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_user, settings.neo4j_password),
    )

    # Pick the right LLM client based on the extraction model prefix
    if settings.extraction_model.startswith("gemini-"):
        from graphiti_core.llm_client.gemini_client import GeminiClient

        llm_client = GeminiClient(
            config=LLMConfig(
                api_key=settings.google_api_key,
                model=settings.extraction_model,
                small_model=(
                    settings.intent_model
                    if settings.intent_model.startswith("gemini-")
                    else "gemini-2.5-flash"
                ),
            ),
            cache=True,
        )
        logger.info(
            "Graphiti using Gemini: model=%s, small_model=%s",
            settings.extraction_model, llm_client.small_model,
        )
    else:
        from graphiti_core.llm_client.anthropic_client import AnthropicClient

        llm_client = AnthropicClient(
            config=LLMConfig(
                api_key=settings.anthropic_api_key,
                model=settings.extraction_model,
                small_model=settings.intent_model,
            ),
            cache=True,
        )
        logger.info(
            "Graphiti using Anthropic: model=%s, small_model=%s",
            settings.extraction_model, settings.intent_model,
        )
    embedder = VoyageAIEmbedder(
        config=VoyageAIEmbedderConfig(
            api_key=settings.voyage_api_key,
            embedding_model=settings.embedding_model,
        ),
    )

    _graphiti = Graphiti(
        settings.neo4j_uri,
        settings.neo4j_user,
        settings.neo4j_password,
        llm_client=llm_client,
        embedder=embedder,
        cross_encoder=TextOverlapCrossEncoder(),
    )
    await _graphiti.build_indices_and_constraints()
    logger.info("Graphiti initialized and connected to Neo4j.")
    return _graphiti


def get_graphiti() -> Graphiti:
    if _graphiti is None:
        raise RuntimeError("Graphiti not initialized. Call init_graphiti() first.")
    return _graphiti


async def close_graphiti():
    global _graphiti, _driver
    if _graphiti is not None:
        await _graphiti.close()
        _graphiti = None
    if _driver is not None:
        await _driver.close()
        _driver = None


def _get_tracker_snapshot(g: Graphiti) -> tuple[int, int]:
    """Snapshot Graphiti's cumulative token usage (input, output)."""
    try:
        total = g.token_tracker.get_total_usage()
        return (total.input_tokens, total.output_tokens)
    except Exception:
        return (0, 0)


async def _record_graphiti_usage(
    operation: str, model: str,
    before: tuple[int, int], after: tuple[int, int],
) -> None:
    """Record the delta between two tracker snapshots to the token_usage table."""
    input_delta = after[0] - before[0]
    output_delta = after[1] - before[1]
    if input_delta <= 0 and output_delta <= 0:
        return
    logger.info(
        "Graphiti episode tokens: input=%d, output=%d, total=%d, operation=%s",
        input_delta, output_delta, input_delta + output_delta, operation,
    )
    try:
        from src.llm.tracking import record_usage

        class _Usage:
            pass

        usage = _Usage()
        usage.input_tokens = input_delta
        usage.output_tokens = output_delta
        usage.cached_tokens = 0
        usage.model = model
        await record_usage(operation, usage)
    except Exception:
        logger.debug("Failed to record Graphiti token usage", exc_info=True)


async def add_episode(
    content: str,
    source: str = "slack",
    metadata: dict | None = None,
    group_id: str = "global",
    reference_time: datetime | None = None,
    custom_extraction_instructions: str | None = None,
) -> str:
    g = get_graphiti()
    ref_time = reference_time or datetime.now(timezone.utc)

    # Build a richer source description from metadata
    source_desc = source
    if metadata:
        parts = [source]
        if metadata.get("author_name"):
            parts.append(f"by {metadata['author_name']}")
        if metadata.get("channel_id"):
            parts.append(f"in channel {metadata['channel_id']}")
        if metadata.get("source_url"):
            parts.append(f"| {metadata['source_url']}")
        source_desc = " ".join(parts)

    # Determine Graphiti's LLM model for tracking
    graphiti_model = settings.extraction_model

    # Serialize episodes and retry on rate limits
    async with _episode_semaphore:
        for attempt in range(_MAX_RETRIES):
            try:
                before = _get_tracker_snapshot(g)
                ep_kwargs = dict(
                    name=f"learning_{ref_time.isoformat()}",
                    episode_body=content,
                    source_description=source_desc,
                    group_id=group_id,
                    reference_time=ref_time,
                )
                if custom_extraction_instructions:
                    ep_kwargs["custom_extraction_instructions"] = (
                        custom_extraction_instructions
                    )
                result = await g.add_episode(**ep_kwargs)

                # Record Graphiti's internal LLM usage
                after = _get_tracker_snapshot(g)
                await _record_graphiti_usage(
                    f"graphiti:{source}", graphiti_model, before, after,
                )

                # Cooldown: let the per-minute token budget recover before
                # releasing the semaphore to the next queued episode.
                await asyncio.sleep(_EPISODE_COOLDOWN)
                if hasattr(result, "episode"):
                    return str(result.episode.uuid)
                return str(result)
            except Exception as e:
                if _is_transient_error(e) and attempt < _MAX_RETRIES - 1:
                    delay = _BASE_DELAY * (2 ** attempt)
                    logger.warning(
                        "Transient error on add_episode, retrying in %.1fs (attempt %d/%d): %s",
                        delay, attempt + 1, _MAX_RETRIES, str(e)[:120],
                    )
                    await asyncio.sleep(delay)
                else:
                    raise


_REMOVE_EPISODE_DELAY = 2.0  # seconds between episode removals (no LLM calls)


async def remove_episodes(episode_ids: list[str]) -> int:
    """Remove episodes from the Graphiti graph.

    Uses graphiti-core's ``remove_episode()`` which safely handles shared entities:
    - Deletes the episode node
    - Deletes edges where this episode was the creating episode
    - Deletes entity nodes only referenced by this single episode

    Returns count of successfully removed episodes.
    """
    if not episode_ids:
        return 0

    g = get_graphiti()
    removed = 0

    async with _episode_semaphore:
        for i, ep_id in enumerate(episode_ids):
            if i > 0:
                await asyncio.sleep(_REMOVE_EPISODE_DELAY)
            try:
                await g.remove_episode(ep_id)
                removed += 1
            except Exception:
                logger.warning("Failed to remove episode %s (may already be gone)", ep_id)

    logger.info("Removed %d/%d episodes from graph", removed, len(episode_ids))
    return removed


async def search(
    query: str,
    num_results: int = 10,
    group_ids: list[str] | None = None,
) -> list[dict]:
    g = get_graphiti()

    config = SearchConfig(
        edge_config=EdgeSearchConfig(
            search_methods=[
                EdgeSearchMethod.cosine_similarity,
                EdgeSearchMethod.bm25,
                EdgeSearchMethod.bfs,
            ],
            reranker=EdgeReranker.rrf,
            bfs_max_depth=2,
        ),
        node_config=NodeSearchConfig(
            search_methods=[
                NodeSearchMethod.cosine_similarity,
                NodeSearchMethod.bm25,
            ],
            reranker=NodeReranker.rrf,
        ),
        limit=num_results,
    )

    results = await g.search_(
        query=query,
        config=config,
        group_ids=group_ids,
    )

    formatted = []
    for edge in getattr(results, "edges", []):
        entry: dict = {
            "fact": edge.fact if hasattr(edge, "fact") else str(edge),
            "name": edge.name if hasattr(edge, "name") else "",
            "created_at": str(edge.created_at) if hasattr(edge, "created_at") else "",
        }
        if hasattr(edge, "source_node_uuid"):
            entry["source_node_uuid"] = str(edge.source_node_uuid)
        if hasattr(edge, "target_node_uuid"):
            entry["target_node_uuid"] = str(edge.target_node_uuid)
        if hasattr(edge, "episodes") and edge.episodes:
            entry["episodes"] = list(edge.episodes)
        formatted.append(entry)

    # Include entity node summaries as supplementary context
    seen_names = {r.get("name", "").lower() for r in formatted}
    for node in getattr(results, "nodes", []):
        name = getattr(node, "name", "")
        summary = getattr(node, "summary", "")
        if name and summary and name.lower() not in seen_names:
            formatted.append({
                "fact": f"{name}: {summary}",
                "name": name,
                "created_at": str(getattr(node, "created_at", "")),
                "type": "entity_summary",
            })
            seen_names.add(name.lower())

    return formatted
