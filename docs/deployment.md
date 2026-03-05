# Deployment Reference

> **First time?** Start with **[getting-started.md](getting-started.md)** — it walks through every step including how to obtain all tokens and keys.

This page is a quick reference for the Docker Compose stack internals.

---

## Services

| Service | Image | Ports | Purpose |
|---|---|---|---|
| `neo4j` | `neo4j:5-community` | 7474 (browser), 7687 (bolt) | Knowledge graph storage |
| `postgres` | `postgres:16` | 5432 | Application data (learnings, query logs, config) |
| `bot` | Built from `Dockerfile` | None (outbound WebSocket only) | Slack bot (Socket Mode) |
| `web` | Built from `Dockerfile` | 8000 | FastAPI web dashboard *(opt-in via `--profile web`)* |

## Internal networking

All service-to-service communication uses Docker Compose's internal DNS:

| From | To | Connection string |
|---|---|---|
| bot, web | neo4j | `bolt://neo4j:7687` |
| bot, web | postgres | `postgresql+asyncpg://kb:<DB_PASSWORD>@postgres:5432/knowledgebase` |

These are hardcoded in `docker-compose.yml` — you never set them in `.env`.

## Data and logs on disk

All persistent data lives under `./data/<COMPOSE_PROJECT_NAME>/` (defaults to `./data/default/`):

| Host path | Mounted to | Contains |
|---|---|---|
| `./data/<name>/neo4j` | `/data` in neo4j | Graph database files |
| `./data/<name>/postgres` | `/var/lib/postgresql/data` in postgres | PostgreSQL database files |
| `./data/<name>/logs/bot` | `/app/logs` in bot | Bot application logs (rotating) |
| `./data/<name>/logs/web` | `/app/logs` in web | Web application logs (rotating) |

Data persists across `docker compose down` / `docker compose up`.

### Log rotation

- **Docker log driver**: `json-file` with 5 x 10 MB per container (configured in `docker-compose.yml`)
- **Application log files**: `RotatingFileHandler` with 5 x 10 MB (`bot.log` through `bot.log.5`)
- **Max disk usage per instance**: ~300 MB of logs

### Viewing logs

```bash
# Live Docker logs (all services)
docker compose logs -f

# Live Docker logs (bot only)
docker compose logs -f bot

# Persistent log file on host (survives docker compose down)
tail -f ./data/default/logs/bot/bot.log
```

### Wiping data

```bash
# Stop everything and delete database volumes
docker compose down
rm -rf ./data/default

# Recreate from scratch
docker compose up -d
```

## Common operations

```bash
# Start bot + databases (default)
docker compose up -d

# Start bot + databases + web dashboard
docker compose --profile web up -d

# View logs
docker compose logs -f bot

# Restart after .env change
docker compose restart bot

# Rebuild after code changes
docker compose up -d --build

# Stop everything (keeps data)
docker compose down
```

## Multi-instance deployments

See the "Running multiple instances" section in [getting-started.md](getting-started.md). Each instance uses a different `COMPOSE_PROJECT_NAME`, which isolates containers, networks, host ports, and data directories automatically.
