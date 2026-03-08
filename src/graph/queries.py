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


async def get_entity_neighborhood(
    entity_name: str, max_hops: int = 2, limit: int = 20,
) -> list[dict]:
    """Fetch all facts within N hops of a named entity."""
    driver = _get_driver()
    query = """
    MATCH (e:Entity) WHERE toLower(e.name) CONTAINS toLower($entity_name)
    MATCH path = (e)-[*1..{max_hops}]-(connected:Entity)
    UNWIND relationships(path) AS r
    WITH DISTINCT r
    WHERE r.fact IS NOT NULL
    RETURN r.fact AS fact, r.name AS name,
           startNode(r).name AS source_entity, endNode(r).name AS target_entity
    LIMIT $limit
    """.replace("{max_hops}", str(max_hops))

    results = []
    async with driver.session() as session:
        result = await session.run(query, entity_name=entity_name, limit=limit)
        async for record in result:
            results.append({
                "fact": record["fact"],
                "name": record["name"],
                "source_entity": record["source_entity"],
                "target_entity": record["target_entity"],
            })
    return results


async def get_episode_facts(episode_id: str, limit: int = 20) -> list[dict]:
    """Fetch relationships extracted from a specific Graphiti episode."""
    driver = _get_driver()
    query = """
    MATCH (s:Entity)-[r]->(t:Entity)
    WHERE r.fact IS NOT NULL AND $episode_id IN r.episodes
    RETURN r.fact AS fact, r.name AS name,
           s.name AS source_entity, t.name AS target_entity
    LIMIT $limit
    """
    results = []
    async with driver.session() as session:
        result = await session.run(query, episode_id=episode_id, limit=limit)
        async for record in result:
            results.append({
                "fact": record.get("fact", ""),
                "name": record.get("name", ""),
                "source_entity": record.get("source_entity", ""),
                "target_entity": record.get("target_entity", ""),
            })
    return results


async def count_entities() -> int:
    driver = _get_driver()
    async with driver.session() as session:
        result = await session.run("MATCH (e:Entity) RETURN count(e) AS cnt")
        record = await result.single()
        return record["cnt"] if record else 0


async def list_entities(
    search: str = "", limit: int = 50, offset: int = 0,
) -> list[dict]:
    """List entities with optional name search filter, ordered by name."""
    driver = _get_driver()
    if search:
        query = """
        MATCH (e:Entity)
        WHERE toLower(e.name) CONTAINS toLower($search)
        RETURN e.name AS name, e.summary AS summary, e.created_at AS created_at
        ORDER BY e.name
        SKIP $offset
        LIMIT $limit
        """
        params = {"search": search, "limit": limit, "offset": offset}
    else:
        query = """
        MATCH (e:Entity)
        RETURN e.name AS name, e.summary AS summary, e.created_at AS created_at
        ORDER BY e.name
        SKIP $offset
        LIMIT $limit
        """
        params = {"limit": limit, "offset": offset}

    results = []
    async with driver.session() as session:
        result = await session.run(query, **params)
        async for record in result:
            results.append({
                "name": record.get("name", ""),
                "summary": record.get("summary", ""),
                "created_at": str(record.get("created_at", "")),
            })
    return results


async def count_relationships() -> int:
    """Count total relationships (edges) in the graph."""
    driver = _get_driver()
    async with driver.session() as session:
        result = await session.run(
            "MATCH ()-[r]->() WHERE r.fact IS NOT NULL RETURN count(r) AS cnt"
        )
        record = await result.single()
        return record["cnt"] if record else 0


async def list_relationships(
    entity_name: str = "", limit: int = 50, offset: int = 0,
) -> list[dict]:
    """List relationships/edges with optional entity name filter, ordered by created_at DESC."""
    driver = _get_driver()
    if entity_name:
        query = """
        MATCH (s:Entity)-[r]->(t:Entity)
        WHERE r.fact IS NOT NULL
          AND (toLower(s.name) CONTAINS toLower($entity_name)
               OR toLower(t.name) CONTAINS toLower($entity_name))
        RETURN r.fact AS fact, r.name AS name,
               s.name AS source_entity, t.name AS target_entity,
               r.created_at AS created_at
        ORDER BY r.created_at DESC
        SKIP $offset
        LIMIT $limit
        """
        params = {"entity_name": entity_name, "limit": limit, "offset": offset}
    else:
        query = """
        MATCH (s:Entity)-[r]->(t:Entity)
        WHERE r.fact IS NOT NULL
        RETURN r.fact AS fact, r.name AS name,
               s.name AS source_entity, t.name AS target_entity,
               r.created_at AS created_at
        ORDER BY r.created_at DESC
        SKIP $offset
        LIMIT $limit
        """
        params = {"limit": limit, "offset": offset}

    results = []
    async with driver.session() as session:
        result = await session.run(query, **params)
        async for record in result:
            results.append({
                "fact": record.get("fact", ""),
                "name": record.get("name", ""),
                "source_entity": record.get("source_entity", ""),
                "target_entity": record.get("target_entity", ""),
                "created_at": str(record.get("created_at", "")),
            })
    return results
