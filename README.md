<p align="center">
  <h1 align="center">KnowledgeBase</h1>
  <p align="center">
    <strong>A self-hosted Slack bot that turns team conversations into a searchable knowledge graph.</strong>
  </p>
  <p align="center">
    <a href="#key-features">Features</a> &middot;
    <a href="#quick-start">Quick Start</a> &middot;
    <a href="#bot-commands">Commands</a> &middot;
    <a href="docs/getting-started.md">Setup Guide</a> &middot;
    <a href="docs/architecture.md">Architecture</a>
  </p>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/python-3.11+-blue.svg" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/deployment-Docker%20Compose-blue.svg" alt="Docker Compose">
  <img src="https://img.shields.io/badge/LLM-Claude%20%2B%20Gemini-purple.svg" alt="Claude + Gemini">
  <img src="https://img.shields.io/badge/graph-Neo4j%20%2B%20Graphiti-green.svg" alt="Neo4j + Graphiti">
</p>

---

KnowledgeBase captures learnings, documents, and data from across your tools — Slack threads, SharePoint documents, Azure DevOps work items, external databases, RSS feeds — and connects them in a knowledge graph powered by [Graphiti](https://github.com/getzep/graphiti) + Neo4j. Ask natural-language questions and get AI-synthesized answers grounded in your team's collective knowledge, with source links back to the originals.

**Built for teams that lose tribal knowledge in Slack threads and scattered documents.**

### Why KnowledgeBase?

- **Knowledge doesn't stay in Slack** — learnings are extracted, linked, and persisted in a graph database
- **Answers cite their sources** — every response includes links back to the original Slack message, SharePoint doc, or wiki page
- **Works where your team already is** — no new apps to adopt, just @mention the bot
- **Self-hosted & private** — runs entirely on your infrastructure via Docker Compose, no data leaves your network
- **Multi-source intelligence** — connects Slack, SharePoint, Azure DevOps, external databases, RSS feeds, and web pages into a single queryable knowledge base
- **Proactive, not just reactive** — detects valuable threads, monitors for anomalies, and surfaces insights before you ask

---

## Quick Start

> See **[docs/getting-started.md](docs/getting-started.md)** for the full step-by-step guide.

```bash
cp .env.example .env   # fill in the required API keys
docker compose up -d   # starts Neo4j, PostgreSQL, bot, and web dashboard
```

**Required keys:** `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `ANTHROPIC_API_KEY`, `VOYAGE_API_KEY`

**Recommended:** `GOOGLE_API_KEY` (enables cheap Gemini models for intent classification and extraction)

### Development

```bash
pip install -e ".[dev]"
pytest
```

---

## Key Features

### Core Knowledge
| Feature | Description |
|---------|-------------|
| **Log knowledge** | @mention the bot with any fact, insight, or update. Also detects implicit saves ("save that", "remember this") |
| **Ask questions** | Get AI-synthesized answers with source links and dates |
| **Thread conversations** | Continue chatting in threads without @mentioning — bot stays quiet in multi-person threads |
| **Discover relationships** | "What connects Acme to gateway failures?" — traverses the knowledge graph |
| **Catch up on topics** | Get a structured briefing on any subject |
| **Learn from threads** | Ingest an entire Slack thread as a coherent knowledge episode |
| **Learn from URLs** | Fetch and ingest content from web pages, SharePoint docs, and DevOps wikis |
| **Action points** | Extract action items from threads or meeting notes |
| **Meeting prep** | Auto-generated briefings pulling from KB, CRM, DevOps, and web monitors |
| **Private notes** | DM the bot for learnings only you can query |
| **Full CRUD** | List, search, update, and delete learnings |

### Reminders
| Feature | Example |
|---------|---------|
| **One-time** | `remind me in 2 hours to check the deploy` |
| **Recurring** | `remind me the 12th every month to send invoices` |
| **Weekly** | `remind me every Monday about the standup` |
| **Daily** | `remind me daily at 9 to check the dashboard` |
| **Channel** | `remind here every Monday about the standup` (posts in channel) |
| **Manage** | `list reminders`, `cancel reminder <id>` |

### Integrations
| Integration | Description |
|-------------|-------------|
| **SharePoint** | Periodic document sync (Word, PDF, Excel, PowerPoint, text). Stale graph data auto-cleaned on re-sync |
| **Azure DevOps** | Query work items, PRs, pipelines live. Create tasks/bugs. Sync wiki pages and Git repo docs. Sprint/Epic progress tracking |
| **External databases** | Natural-language questions against live databases with auto-generated, validated SQL |
| **Web monitoring** | RSS feeds, Google News, web page change detection with LLM-scored relevance |

### Proactive Intelligence
| Feature | Description |
|---------|-------------|
| **Smart thread watcher** | Scans all channels every 2h for valuable threads (5+ messages with decisions, troubleshooting, conclusions). Suggests saving with a single reaction |
| **Anomaly detection** | Scheduled tasks with `--anomaly` compare live data against historical baselines. Alerts only on significant deviations |

### Automation
| Feature | Description |
|---------|-------------|
| **Scheduled tasks** | Recurring checks against databases, URLs, or the knowledge base with conditional Slack alerts |
| **Coding tasks** | Auto-implement Azure DevOps work items via Claude Code CLI — clone, branch, implement, create draft PR |
| **Document publishing** | Generate structured documents from KB and publish to SharePoint with two-way sync |
| **Weekly digests** | Automatic progress briefings combining merged PRs, new learnings, and goal progress |
| **PR review nudges** | Daily open PR reminders posted to project channels |

---

## Bot Commands

### Knowledge

```
@bot <any statement>              Save as a learning
@bot <any question>               Search and answer with sources
@bot kb: <question>               Force knowledge base (skip DB/DevOps)
@bot query crm: <question>        Query a specific external database
@bot What connects X to Y?        Discover entity relationships
@bot catch me up on <topic>       Structured topic briefing
@bot prep meeting with <topic>    Multi-source meeting briefing
@bot learn this thread            Ingest current thread
@bot learn from <url>             Learn from a URL
@bot action points                Extract action items from thread
```

### Reminders

```
@bot remind me in 2h to ...               One-time reminder (DM)
@bot remind me every Monday about ...      Recurring weekly
@bot remind me the 12th every month ...    Recurring monthly
@bot remind here daily at 9 ...            Channel reminder
@bot list reminders                        Show active reminders
@bot cancel reminder <id>                  Cancel a reminder
```

### Knowledge Management

```
@bot list my learnings             Recent learnings
@bot search learnings about "X"    Search by topic
@bot update learning <id> "text"   Update a learning
@bot delete learning <id>          Soft-delete a learning
@bot stats                         Knowledge base metrics
@bot sources                       Synced document overview
@bot export                        Export all learnings as JSON
```

### DevOps

```
@bot create task: Title              Create work item
@bot create bug in Oxiom: Title      Create in specific project
@bot open prs [project]              Open pull requests
@bot pr status [project]             PR status
@bot goal progress [project]         Sprint/Epic progress
@bot digest [project]                Weekly progress briefing
```

### Monitors & Tasks

```
@bot monitor add <url>                        Add web monitor (auto-detects RSS)
@bot monitor add search <keywords>            Monitor Google News
@bot monitor list/check/pause/resume/remove   Manage monitors

@bot task add db every 1h --anomaly: <instruction>   Scheduled DB check with anomaly detection
@bot task add web <url> every 6h: <instruction>      Scheduled URL check
@bot task add kb daily 09:00: <instruction>           Scheduled KB check
@bot task list/check/pause/resume/remove/history      Manage tasks
```

### Document Publishing

```
@bot doc publish <topic> [to <folder>]    Publish knowledge to SharePoint
@bot doc list                             List published documents
@bot doc refresh <topic>                  Re-generate a document
@bot doc auto <topic> every Nh            Enable auto-refresh
```

### Other

```
@bot listen here / stop listening    Toggle passive channel listening
@bot code add <project/repo> ...     Set up coding task automation
@bot help                            Show help message
DM the bot                           Same as above, but learnings are private
```

---

## Architecture

```
                          ┌──────────────────────────────────────────┐
                          │              Slack Workspace             │
                          │  @mention  |  DM  |  thread  |  react   │
                          └──────────────────┬───────────────────────┘
                                             │
                                             v
┌────────────────────────────────────────────────────────────────────────────┐
│                            KnowledgeBase Bot                               │
│                                                                            │
│  ┌─────────────┐   ┌──────────────┐   ┌─────────────┐   ┌──────────────┐ │
│  │   Intent     │   │   Handlers   │   │  Scheduler  │   │   Thread     │ │
│  │ Classifier   │──>│  (commands,  │   │  (digests,  │   │  Watcher     │ │
│  │ (regex+LLM)  │   │  questions,  │   │  monitors,  │   │  (proactive  │ │
│  └─────────────┘   │  learnings)  │   │  tasks,     │   │   scanning)  │ │
│                     └──────┬───────┘   │  PR nudges) │   └──────────────┘ │
│                            │           └──────┬──────┘                     │
│              ┌─────────────┼──────────────────┼────────────┐              │
│              v             v                  v            v              │
│  ┌──────────────┐  ┌──────────────┐  ┌─────────────┐  ┌────────────┐    │
│  │   Graphiti   │  │   Claude /   │  │  External   │  │ SharePoint │    │
│  │   + Neo4j    │  │   Gemini     │  │  Databases  │  │ / DevOps   │    │
│  │  (knowledge  │  │  (synthesis, │  │  (SQL gen   │  │ (document  │    │
│  │   graph)     │  │   scoring)   │  │   + exec)   │  │   sync)    │    │
│  └──────────────┘  └──────────────┘  └─────────────┘  └────────────┘    │
│              │                                                            │
│              v                                                            │
│  ┌──────────────────────────────────────────────────────────────────┐    │
│  │                    PostgreSQL (state, history, logs)              │    │
│  └──────────────────────────────────────────────────────────────────┘    │
└────────────────────────────────────────────────────────────────────────────┘
```

## Tech Stack

| Component | Technology |
|-----------|------------|
| Bot framework | [slack-bolt](https://slack.dev/bolt-python/) with Socket Mode (no public URL needed) |
| LLM | [Anthropic Claude](https://www.anthropic.com/) (synthesis, SQL) + [Google Gemini](https://ai.google.dev/) (intent, extraction) with automatic fallback |
| Knowledge graph | [Graphiti](https://github.com/getzep/graphiti) + [Neo4j](https://neo4j.com/) 5 Community |
| Application DB | [PostgreSQL](https://www.postgresql.org/) 16 + SQLAlchemy async |
| Embeddings | [Voyage AI](https://www.voyageai.com/) (`voyage-3`) |
| Document sync | SharePoint (Microsoft Graph API), Azure DevOps wikis & repos |
| Web monitoring | RSS/Atom feeds, Google News RSS, web page change detection |
| Web dashboard | [FastAPI](https://fastapi.tiangolo.com/) + [HTMX](https://htmx.org/) + Jinja2 |
| Scheduler | [APScheduler](https://apscheduler.readthedocs.io/) |
| Deployment | Docker Compose |

## Project Structure

```
src/
  main.py                  # Entry point
  config.py                # Settings (env vars via pydantic-settings)
  slack/
    app.py                 # Slack Bolt app (Socket Mode)
    handlers.py            # Event handlers (mentions, DMs, reactions, threads)
    formatters.py          # Block Kit message formatting
  knowledge/
    intent.py              # Intent classification (regex + LLM fallback)
    ingestion.py           # Learning ingestion -> Graphiti + PostgreSQL
    retrieval.py           # Search + Claude answer synthesis
    crud.py                # List, update, delete, export
    reminders.py           # One-shot + recurring reminders
    thread_watcher.py      # Proactive thread scanning
    meeting_prep.py        # Multi-source meeting briefings
    actions.py             # Action point extraction
    followup.py            # Follow-up question generation
    goals.py               # Sprint/Epic progress tracking
    publish.py             # SharePoint document publishing
    url_learning.py        # URL content fetch + ingest
  llm/
    client.py              # Claude + Gemini with auto-fallback
    prompts.py             # All LLM prompt templates
  graph/
    client.py              # Graphiti client + Neo4j
    queries.py             # Custom graph queries
  db/
    database.py            # PostgreSQL connection + migrations
    models.py              # SQLAlchemy models
    config_crud.py         # Generic BotConfig CRUD
    migrations/            # Alembic migrations
  tasks/                   # Scheduled task automation
  monitors/                # Web monitoring (RSS, news, pages)
  coding/                  # Claude Code auto-implementation
  connectors/              # SharePoint sync
  devops/                  # Azure DevOps integration
  external_db/             # Natural-language database queries
  web/                     # FastAPI dashboard
  scheduler/               # APScheduler jobs
  utils/                   # Shared utilities
```

## Documentation

| Guide | Description |
|-------|-------------|
| [Getting Started](docs/getting-started.md) | Full setup guide (Slack app, API keys, Docker) |
| [Architecture](docs/architecture.md) | System design and component overview |
| [Data Model](docs/data-model.md) | Neo4j graph and PostgreSQL schemas |
| [User Flows](docs/user-flows.md) | Detailed interaction flow diagrams |
| [Deployment](docs/deployment.md) | Docker Compose reference and configuration |
| [Coding Tasks](docs/coding-tasks.md) | Auto-implementation via Claude Code |
| [Document Publishing](docs/document-publishing.md) | SharePoint publishing with two-way sync |
| [Remote Access](docs/remote-view.md) | SSH tunnel setup for dashboard access |

## Configuration

All configuration is via environment variables. Copy `.env.example` to `.env` and fill in your keys.

| Variable | Required | Description |
|----------|----------|-------------|
| `SLACK_BOT_TOKEN` | Yes | Slack bot token (`xoxb-...`) |
| `SLACK_APP_TOKEN` | Yes | Slack app-level token (`xapp-...`) |
| `ANTHROPIC_API_KEY` | Yes | Anthropic API key for Claude |
| `VOYAGE_API_KEY` | Yes | Voyage AI API key for embeddings |
| `GOOGLE_API_KEY` | Recommended | Google AI key for Gemini (cheap intent/extraction) |
| `CONNECTOR_*` | Optional | SharePoint document sync |
| `AZURE_DEVOPS_*` | Optional | DevOps integration (PRs, work items, wikis) |
| `EXT_DB_*_URL` | Optional | External database connections |
| `MONITOR_NEWS_CHANNEL` | Optional | Channel for web monitor alerts |
| `DIGEST_CHANNEL_ID` | Optional | Channel for weekly digest |

See [`.env.example`](.env.example) for the full reference with all options.

## Contributing

Contributions are welcome! This project uses:

- **Python 3.11+** with type hints
- **ruff** for linting (line-length 100)
- **pytest** + **pytest-asyncio** for tests
- **Alembic** for database migrations

```bash
# Setup
pip install -e ".[dev]"

# Run tests
pytest

# Lint
ruff check src/
```

When adding a new command, update:
1. `src/knowledge/intent.py` — command patterns and examples
2. `src/slack/handlers.py` — dispatch and handler function
3. `src/slack/formatters.py` — help text
4. `src/llm/prompts.py` — LLM prompts (if applicable)

## License

[MIT](LICENSE) - Johan Gustafsson
