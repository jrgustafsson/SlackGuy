# Remote Access

## SSH Tunnel

Services run inside Docker containers and are not directly exposed on the host. Access them remotely via SSH port forwarding to the Docker container IPs.

### Find container IPs

On the server, look up the IP of each container you need:

```bash
docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' knowledgebase-neo4j-1
docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' knowledgebase-postgres-1
docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' knowledgebase-web-1
```

> If you use a custom `COMPOSE_PROJECT_NAME` (e.g. `kb-acme`), replace `knowledgebase` with that name (e.g. `kb-acme-neo4j-1`).

### Forward ports

From your local machine, forward to the container IPs (replace with the actual IPs from above):

```bash
ssh -L 7474:172.23.0.2:7474 -L 7687:172.23.0.2:7687 -L 5432:172.23.0.3:5432 -L 8000:172.23.0.4:8000 service_johan
```

Then open in your browser:
- **http://localhost:8000** — Web dashboard
- **http://localhost:7474** — Neo4j Browser

> **Note:** Container IPs may change after `docker compose down/up`. Re-run the `docker inspect` commands to get the current IPs.

## Web Dashboard

The web dashboard starts automatically with `docker compose up -d` (no `--profile` needed). It provides a browser-based UI for reviewing learnings, browsing the knowledge graph, viewing analytics (including LLM token usage), and updating settings.

### Pages

| Path | Description |
|------|-------------|
| `/` | Dashboard with stats (learnings, entities, relationships, monitors) |
| `/learnings` | Browse, search, and filter learnings (by author, scope, source type) |
| `/learnings/<id>` | Learning detail with full text, metadata, and extracted graph facts |
| `/graph` | Browse Neo4j entities and relationships with search |
| `/analytics` | Query stats, response times, top contributors, LLM token usage |
| `/admin` | Monitor context, model settings, digest config, data export |

---

## Neo4j Browser

The Neo4j Browser provides an interactive graph visualization and Cypher query console.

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
