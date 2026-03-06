# Architecture

## System Overview

```
Slack Users
    |
  @mention / DM / query
    |
Slack Bolt App (Socket Mode)
    |
    +-- Intent Classifier (Claude Haiku)
    |       |
    |       +-- Learning --> Graphiti add_episode() --> Neo4j
    |       |                                      +-> PostgreSQL
    |       +-- Question --> Router
    |       |       +-- External DB match --> SQL gen --> Execute --> Claude synthesis --> Reply
    |       |       +-- No match --> Graphiti search() --> Claude synthesis --> Reply
    |       +-- Command  --> CRUD operations --> PostgreSQL
    |
    +-- External DB connections (CRM, IoT, etc.)
    +-- APScheduler (weekly digest)
    +-- FastAPI Web Dashboard
```

## Components

### Slack Bot (src/slack/)
- **Socket Mode**: WebSocket connection, no public URL needed
- Handles @mentions in channels and DMs
- Thread-based replies
- Reaction-based feedback

### Intent Classification (src/knowledge/intent.py)
- Regex-based command detection (fast path)
- Claude Haiku for learning vs question classification (LLM fallback)

### Knowledge Graph (src/graph/)
- **Graphiti**: Automatic entity/relationship extraction from text
- **Neo4j**: Graph storage with Cypher queries
- Episodes (learnings) decomposed into entities + facts + relationships

### Retrieval (src/knowledge/retrieval.py)
- Graphiti hybrid search (vector + graph)
- Claude Sonnet for answer synthesis
- Relationship discovery via graph traversal

### PostgreSQL (src/db/)
- Learning metadata (CRUD operations)
- Query logs (analytics)
- Bot configuration

### External Database Querying (src/external_db/)
- **Config**: JSON-based database definitions + env var connection strings
- **Schema discovery**: Auto-discovers tables/columns from `information_schema`, caches 6 hours
- **SQL generation**: Claude generates read-only SELECT queries from natural language + schema
- **SQL validation**: Blocks writes, sensitive columns, system catalogs, enforces LIMIT, strips comments
- **Executor**: Async query execution with timeouts and row limits
- **Router**: Keyword matching to auto-detect which database to query

### Web Dashboard (src/web/)
- FastAPI + Jinja2 + HTMX
- Browse/search learnings
- Analytics (query stats, contributors)
- Admin (config, export)
