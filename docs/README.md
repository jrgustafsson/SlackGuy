# KnowledgeBase - Team Knowledge Bot

A Slack-based team knowledge bot where members can add learnings, ask questions, and discover relationships across team knowledge.

## Quick Start

See **[getting-started.md](getting-started.md)** for the full step-by-step guide covering:
- How to create the Slack app and get both tokens
- How to get Anthropic and Voyage AI API keys
- How to configure `.env` and run `docker compose up`
- Verification and troubleshooting

### TL;DR

```bash
cp .env.example .env   # fill in the 4 required API keys
docker compose up -d   # starts Neo4j, PostgreSQL, bot, and web dashboard
```

### Development

```bash
pip install -e ".[dev]"
pytest
```

## Architecture

See [architecture.md](architecture.md) for the full architecture overview.

## Key Features

- **Add learnings** via @mention or DM
- **Ask questions** with AI-synthesized answers
- **Discover relationships** across knowledge ("What connects X to Y?")
- **Full CRUD** (create, read, update, delete learnings)
- **Weekly digest** summarizing new knowledge
- **Onboarding mode** ("catch me up on...")
- **Web dashboard** for browsing, analytics, and admin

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
