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


class NoOpCrossEncoder(CrossEncoderClient):
    async def rank(self, query: str, passages: list[str]) -> list[tuple[str, float]]:
        return [(p, 1.0) for p in passages]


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
        config=VoyageAIEmbedderConfig(api_key=settings.voyage_api_key),
    )

    _graphiti = Graphiti(
        settings.neo4j_uri,
        settings.neo4j_user,
        settings.neo4j_password,
        llm_client=llm_client,
        embedder=embedder,
        cross_encoder=NoOpCrossEncoder(),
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
    reference_time: datetime | None = None,
) -> str:
    g = get_graphiti()
    ref_time = reference_time or datetime.now(timezone.utc)
    result = await g.add_episode(
        name=f"learning_{ref_time.isoformat()}",
        episode_body=content,
        source_description=source,
        reference_time=ref_time,
    )
    if hasattr(result, "episode"):
        return str(result.episode.uuid)
    return str(result)


async def search(
    query: str,
    num_results: int = 10,
) -> list[dict]:
    g = get_graphiti()
    results = await g.search(query=query, num_results=num_results)

    formatted = []
    for edge in results:
        formatted.append({
            "fact": edge.fact if hasattr(edge, "fact") else str(edge),
            "name": edge.name if hasattr(edge, "name") else "",
            "created_at": str(edge.created_at) if hasattr(edge, "created_at") else "",
        })
    return formatted


async def get_entity_by_name(name: str) -> list[dict]:
    g = get_graphiti()
    results = await g.search(query=name, num_results=5)
    return [
        {
            "fact": r.fact if hasattr(r, "fact") else str(r),
            "name": r.name if hasattr(r, "name") else "",
        }
        for r in results
    ]
