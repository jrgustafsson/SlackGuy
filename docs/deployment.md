# Deployment Reference

> **First time?** Start with **[getting-started.md](getting-started.md)** - it walks through every step including how to obtain all tokens and keys.

This page is a quick reference for the Docker Compose stack internals.

---

## Services

| Service | Image | Ports | Purpose |
|---|---|---|---|
| `neo4j` | `neo4j:5-community` | 7474 (browser), 7687 (bolt) | Knowledge graph storage |
| `postgres` | `postgres:16` | 5432 | Application data (learnings, query logs, config) |
| `bot` | Built from `Dockerfile` | None (outbound WebSocket only) | Slack bot (Socket Mode) |
| `web` | Built from `Dockerfile` | 8000 | FastAPI web dashboard |

## Internal networking

All service-to-service communication uses Docker Compose's internal DNS:

| From | To | Connection string |
|---|---|---|
| bot, web | neo4j | `bolt://neo4j:7687` |
| bot, web | postgres | `postgresql+asyncpg://kb:<DB_PASSWORD>@postgres:5432/knowledgebase` |

These are hardcoded in `docker-compose.yml` - you never set them in `.env`.

## Data volumes

| Volume | Mounted to | Contains |
|---|---|---|
| `neo4j_data` | `/data` in neo4j container | Graph database files |
| `pg_data` | `/var/lib/postgresql/data` in postgres container | PostgreSQL database files |

Data persists across `docker compose down` / `docker compose up`. To wipe everything and start fresh:

```bash
docker compose down -v
```

## Common operations

```bash
# Start everything
docker compose up -d

# View logs
docker compose logs -f bot

# Restart after .env change
docker compose restart bot

# Rebuild after code changes
docker compose up -d --build

# Stop everything (keeps data)
docker compose down

# Stop everything and delete data
docker compose down -v
```
