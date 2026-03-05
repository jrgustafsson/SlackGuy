import logging
from datetime import datetime, timezone

from graphiti_core import Graphiti
from graphiti_core.cross_encoder.client import CrossEncoderClient
from graphiti_core.embedder.voyage import VoyageAIEmbedder, VoyageAIEmbedderConfig
from graphiti_core.llm_client.anthropic_client import AnthropicClient
from graphiti_core.llm_client.config import LLMConfig
from neo4j import AsyncGraphDatabase

from src.config import settings

logger = logging.getLogger(__name__)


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


_graphiti: Graphiti | None = None
_driver = None


async def init_graphiti() -> Graphiti:
    global _graphiti, _driver
    _driver = AsyncGraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_user, settings.neo4j_password),
    )

    llm_client = AnthropicClient(
        config=LLMConfig(
            api_key=settings.anthropic_api_key,
            model=settings.extraction_model,
            small_model=settings.intent_model,
        ),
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


async def add_episode(
    content: str,
    source: str = "slack",
    metadata: dict | None = None,
    group_id: str = "global",
    reference_time: datetime | None = None,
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
        source_desc = " ".join(parts)

    result = await g.add_episode(
        name=f"learning_{ref_time.isoformat()}",
        episode_body=content,
        source_description=source_desc,
        group_id=group_id,
        reference_time=ref_time,
    )
    if hasattr(result, "episode"):
        return str(result.episode.uuid)
    return str(result)


async def search(
    query: str,
    num_results: int = 10,
    group_ids: list[str] | None = None,
) -> list[dict]:
    g = get_graphiti()

    kwargs: dict = {"query": query, "num_results": num_results}
    if group_ids:
        kwargs["group_ids"] = group_ids

    results = await g.search(**kwargs)

    formatted = []
    for edge in results:
        entry: dict = {
            "fact": edge.fact if hasattr(edge, "fact") else str(edge),
            "name": edge.name if hasattr(edge, "name") else "",
            "created_at": str(edge.created_at) if hasattr(edge, "created_at") else "",
        }
        # Include source/target entity names if available
        if hasattr(edge, "source_node_uuid"):
            entry["source_node_uuid"] = str(edge.source_node_uuid)
        if hasattr(edge, "target_node_uuid"):
            entry["target_node_uuid"] = str(edge.target_node_uuid)
        formatted.append(entry)
    return formatted
