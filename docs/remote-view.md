# Remote Access

## Web Dashboard

The web dashboard provides a browser-based UI for reviewing learnings, browsing the knowledge graph, viewing analytics, and updating settings.

### Start the web service

```bash
docker compose --profile web up -d
```

### SSH tunnel (if not exposed publicly)

```bash
ssh -L 8000:<HOST_IP>:${WEB_PORT:-8000} service_johan
```

Then open **http://localhost:8000** in your browser.

### Pages

| Path | Description |
|------|-------------|
| `/` | Dashboard with stats (learnings, entities, relationships, monitors) |
| `/learnings` | Browse, search, and filter learnings (by author, scope, source type) |
| `/learnings/<id>` | Learning detail with full text, metadata, and extracted graph facts |
| `/graph` | Browse Neo4j entities and relationships with search |
| `/analytics` | Query stats, response times, top contributors |
| `/admin` | Monitor context, model settings, digest config, data export |

---

## Neo4j Browser

The Neo4j Browser provides an interactive graph visualization and Cypher query console.

### 1. Identify the right container

When multiple Neo4j instances are running (different compose projects), find the right one:

```bash
docker ps --filter ancestor=neo4j:5-community --format "table {{.Names}}\t{{.Status}}\t{{.Networks}}"
```

Container names are prefixed with `COMPOSE_PROJECT_NAME` (e.g. `zyax-neo4j-1`).

### 2. Get the container's internal IP

```bash
docker inspect -f '{{range.NetworkSettings.Networks}}{{.IPAddress}}{{end}}' zyax-neo4j-1
```

### 3. SSH tunnel to the container

From your local machine, tunnel both the Browser UI (7474) and Bolt (7687) ports directly to the container IP — no need to expose ports in `docker-compose.yml`:

```bash
ssh -L 7474:<CONTAINER_IP>:7474 -L 7687:<CONTAINER_IP>:7687 service_johan
```

Then open **http://localhost:7474** in your local browser.

**Login:** `neo4j` / value of `NEO4J_PASSWORD` (default: `changeme`)

### Useful Cypher queries

```cypher
-- All entities and their relationships
MATCH (a:Entity)-[r]->(b:Entity) RETURN a, r, b LIMIT 100

-- Find a specific entity's neighborhood
MATCH (e:Entity)-[r]-(connected:Entity)
WHERE toLower(e.name) CONTAINS 'transschakt'
RETURN e, r, connected

-- List all entity names
MATCH (e:Entity) RETURN e.name, e.summary ORDER BY e.name

-- Count entities and relationships
MATCH (e:Entity) RETURN count(e) AS entities
UNION ALL
MATCH ()-[r]->() RETURN count(r) AS relationships
```

The browser renders an interactive graph visualization — click nodes to expand neighbors.
