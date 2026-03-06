# KnowledgeBase - Team Knowledge Bot

A Slack-based team knowledge bot built for CRM and Tech/IoT teams. Capture customer insights, device debug findings, and operational knowledge — then query it all with natural language.

## Quick Start

See **[getting-started.md](getting-started.md)** for the full step-by-step guide covering:
- How to create the Slack app and get both tokens
- How to get Anthropic and Voyage AI API keys
- How to configure `.env` and run `docker compose up`
- Verification and troubleshooting

### TL;DR

```bash
cp .env.example .env   # fill in the 4 required API keys
docker compose up -d   # starts Neo4j, PostgreSQL, and the bot

# Optional: include the web dashboard
docker compose --profile web up -d
```

### Development

```bash
pip install -e ".[dev]"
pytest
```

## Key Features

- **Log knowledge** — mention the bot with any fact, insight, or update
- **Ask questions** — get AI-synthesized answers grounded in team knowledge
- **Discover relationships** — "What connects Acme to gateway failures?"
- **Catch up on topics** — get a structured briefing on any subject
- **Learn from threads** — ingest an entire Slack thread (post-mortems, debug sessions)
- **Passive channel listening** — silently capture all messages in a channel (toggle per channel)
- **Query external databases** — ask natural-language questions against live CRM/IoT databases (LLM-generated SQL with safety guardrails)
- **SharePoint integration** — periodically sync documents from SharePoint into the knowledge graph (supports Word, PDF, Excel, PowerPoint, and plain text)
- **Azure DevOps integration** — query work items, PRs, and pipelines live; optionally sync wiki pages into the knowledge graph
- **Full CRUD** — list, search, update, and delete learnings
- **Stats & export** — knowledge base metrics and JSON export
- **Weekly digest** — automatic summary of new knowledge posted to a channel
- **Private notes** — DM the bot for learnings only you can query
- **Web dashboard** *(optional)* — browse, search, and manage knowledge from a browser

## Bot Commands

| Command | Description |
|---|---|
| `@bot <any statement>` | Saves it as a learning |
| `@bot <any question>` | Searches knowledge and returns an AI answer (auto-queries external DBs if keywords match) |
| `@bot query crm: <question>` | Explicitly queries a named external database |
| `@bot What connects X to Y?` | Discovers relationships between entities |
| `@bot catch me up on <topic>` | Structured briefing on a topic |
| `@bot learn this thread` | Ingests the current thread (use inside a thread) |
| `@bot listen here` | Enables passive listening in the current channel |
| `@bot stop listening` | Disables passive listening |
| `@bot list my learnings` | Shows your recent learnings |
| `@bot list learnings about "X"` | Searches learnings by topic |
| `@bot update learning <id> "text"` | Updates a learning |
| `@bot delete learning <id>` | Soft-deletes a learning |
| `@bot stats` | Shows total, weekly, and personal learning counts |
| `@bot export` | Exports all learnings as JSON |
| `@bot help` | Shows the help message |
| DM the bot | Same as above, but learnings are private |

## Tech Stack

| Component | Technology |
|---|---|
| Slack integration | slack-bolt (Socket Mode) |
| LLM | Claude (Anthropic API) |
| Knowledge graph | Graphiti + Neo4j |
| Application DB | PostgreSQL |
| Embeddings | Voyage AI |
| Web dashboard | FastAPI + HTMX + Jinja2 |
| Scheduler | APScheduler |
| Deployment | Docker Compose |

## Documentation

- [Getting Started](getting-started.md) — full setup guide
- [Architecture](architecture.md) — system design and components
- [Data Model](data-model.md) — Neo4j graph and PostgreSQL schemas
- [User Flows](user-flows.md) — detailed interaction flows
- [Deployment](deployment.md) — Docker Compose reference
- [Phases](phases.md) — implementation roadmap
