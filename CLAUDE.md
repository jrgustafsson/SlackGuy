# CLAUDE.md - KnowledgeBase

## Project Overview

Slack-based team knowledge bot for CRM and Tech/IoT use cases. Team members @mention the bot or DM it to add learnings; ask natural-language questions to get AI-synthesized answers grounded in the team's collective knowledge. Self-hosted via Docker Compose.

## Tech Stack

| Component | Technology |
|---|---|
| Bot framework | `slack-bolt` with Socket Mode (no public URL needed) |
| LLM | Anthropic Claude — Haiku for intent classification, Sonnet for extraction/synthesis |
| Embeddings | Voyage AI (`voyage-3`) |
| Knowledge graph | Graphiti (`graphiti-core`) + Neo4j 5 Community |
| Application DB | PostgreSQL 16 + SQLAlchemy async (`asyncpg`) |
| Web dashboard | FastAPI + Jinja2 + HTMX (optional, behind Docker profile `web`) |
| Scheduler | APScheduler (weekly digest) |
| Deployment | Docker Compose (neo4j + postgres + bot + optional web) |

## Project Structure

```
src/
  main.py              # Entry point: logging setup, init, start bot
  config.py            # Pydantic Settings (all env vars)
  async_loop.py        # Shared async event loop for sync->async bridging
  slack/
    app.py             # Slack Bolt app creation (Socket Mode)
    handlers.py        # Event handlers (@mention, DM, passive listen, commands)
    formatters.py      # Block Kit message formatting, help text
  knowledge/
    intent.py          # Intent classification (regex patterns + Claude fallback)
    ingestion.py       # Learning ingestion -> Graphiti + PostgreSQL
    retrieval.py       # Search Graphiti + Claude answer synthesis
    crud.py            # Update, delete, list, export, stats
    listening.py       # Per-channel passive listening state (bot_config table)
  llm/
    client.py          # Anthropic Claude client wrapper
    prompts.py         # Prompt templates
  graph/
    client.py          # Graphiti client setup + Neo4j connection
    queries.py         # Custom graph queries
  db/
    database.py        # PostgreSQL connection + session factory
    models.py          # SQLAlchemy models (Learning, QueryLog, BotConfig)
    migrations/        # Alembic migrations
  scheduler/
    jobs.py            # Weekly digest job
  external_db/
    config.py          # Load DB configs from JSON + env vars
    connections.py     # Async engine pool per external DB
    schema.py          # Schema discovery, caching, LLM formatting
    sql_generator.py   # Claude generates SQL from question + schema
    sql_validator.py   # Safety: block writes, sensitive columns, enforce LIMIT
    executor.py        # Execute with timeout + row limit, format results
    router.py          # Keyword matching to pick the right DB(s)
  web/
    app.py             # FastAPI app
    routes/            # learnings, analytics, admin
    templates/         # Jinja2 + HTMX templates
```

## Key Patterns

- **Sync/async bridging**: Slack Bolt runs synchronously. All async code (DB, Graphiti, LLM) is called via `run_async()` from `src/async_loop.py`, which manages a dedicated background event loop.
- **Intent classification**: Fast regex matching in `intent.py` for known commands, falls back to Claude Haiku for ambiguous messages.
- **Scoping**: Learnings are `global` (channel @mention), `channel`-scoped, or `private` (DM). Retrieval respects visibility.
- **Passive listening**: Channels where `listen here` was invoked silently ingest all messages. State stored in `bot_config` table with key prefix `listen_channel:`.
- **Thread learning**: `learn this thread` fetches full thread via Slack API and ingests all messages as a single episode.
- **External DB querying**: Questions auto-route to external databases via keyword matching. Claude generates read-only SQL from schema + question. Safety layers: SQL validation, sensitive column blocking, timeouts, row limits. Config via `external_databases.json` + env vars; silently disabled when missing.

## Docker Compose

- Databases use **named volumes** (`neo4j_data`, `pg_data`) — avoids Linux permission issues with bind mounts. `COMPOSE_PROJECT_NAME` automatically prefixes volumes for multi-instance isolation.
- Database ports are **not exposed** to the host — only accessed via Docker internal DNS.
- Web dashboard is behind `profiles: ["web"]` — only starts with `docker compose --profile web up -d`.
- Application logs bind-mounted to `./logs/bot/` and `./logs/web/` with `RotatingFileHandler` (5 x 10 MB).
- Docker log rotation configured via `x-logging` YAML anchor (json-file driver, 5 x 10 MB).
- Multi-instance: use `docker compose --env-file .env.teamX up -d` with unique `COMPOSE_PROJECT_NAME` per instance.

## Known Gotchas

- **Neo4j property warnings**: On fresh Graphiti graphs, Neo4j warns about missing `episodes` and `fact_embedding` properties. These are harmless — suppressed via `logging.getLogger("neo4j.notifications").setLevel(logging.ERROR)`.
- **`--env-file` scope**: `docker compose --env-file .env.x` must be on every command (build, up, down, logs). Running `docker compose build && docker compose --env-file .env.x up` won't pass the env file to build.
- **Linux bind mount permissions**: Neo4j (uid 7474) and Postgres (uid 999) can't write to host directories owned by other users. That's why databases use named volumes, not bind mounts.
- **Port conflicts with multi-instance**: Database ports aren't exposed, so only `WEB_PORT` needs to differ between instances (and only when using `--profile web`).

## Environment Variables

Required: `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `ANTHROPIC_API_KEY`, `VOYAGE_API_KEY`

Optional: `NEO4J_PASSWORD`, `DB_PASSWORD`, `DIGEST_CHANNEL_ID`, `DIGEST_CRON_DAY`, `DIGEST_CRON_HOUR`, `COMPOSE_PROJECT_NAME`, `WEB_PORT`, `EXTERNAL_DB_CONFIG_PATH`, `EXT_DB_<NAME>_URL`

See `.env.example` for full reference.

## Development

- Python 3.11+, ruff for linting (line-length 100)
- Tests: `pytest` with `pytest-asyncio` (auto mode)
- Alembic migrations run automatically on startup via `init_db()`. Migrations are idempotent (safe to re-run). `create_all` handles new tables, `alembic upgrade head` handles schema changes to existing tables.

## Commit Convention

All commits must use **brief, single-sentence messages**. No co-authored-by lines. No multi-line descriptions. Example: `Add passive channel listening feature`
