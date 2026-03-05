import logging

from src.config import settings

logger = logging.getLogger(__name__)


def _get_driver():
    from src.graph.client import _driver
    if _driver is None:
        raise RuntimeError("Graph client not initialized. Call init_graphiti() first.")
    return _driver


async def find_paths_between(entity_a: str, entity_b: str, max_depth: int = 4) -> list[dict]:
    driver = _get_driver()
    query = """
    MATCH (a:Entity) WHERE toLower(a.name) CONTAINS toLower($entity_a)
    MATCH (b:Entity) WHERE toLower(b.name) CONTAINS toLower($entity_b)
    MATCH path = shortestPath((a)-[*1..{max_depth}]-(b))
    RETURN [n IN nodes(path) | n.name] AS node_names,
           [r IN relationships(path) | r.name] AS rel_names,
           length(path) AS depth
    LIMIT 5
    """.replace("{max_depth}", str(max_depth))

    results = []
    async with driver.session() as session:
        result = await session.run(query, entity_a=entity_a, entity_b=entity_b)
        async for record in result:
            results.append({
                "nodes": record["node_names"],
                "relationships": record["rel_names"],
                "depth": record["depth"],
            })
    return results


async def get_recent_entities(days: int = 7, limit: int = 20) -> list[dict]:
    driver = _get_driver()
    query = """
    MATCH (e:Entity)
    WHERE e.created_at >= datetime() - duration({days: $days})
    RETURN e.name AS name, e.summary AS summary, e.created_at AS created_at
    ORDER BY e.created_at DESC
    LIMIT $limit
    """
    results = []
    async with driver.session() as session:
        result = await session.run(query, days=days, limit=limit)
        async for record in result:
            results.append({
                "name": record["name"],
                "summary": record.get("summary", ""),
                "created_at": str(record.get("created_at", "")),
            })
    return results


async def count_entities() -> int:
    driver = _get_driver()
    async with driver.session() as session:
        result = await session.run("MATCH (e:Entity) RETURN count(e) AS cnt")
        record = await result.single()
        return record["cnt"] if record else 0
