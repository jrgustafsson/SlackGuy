# KnowledgeBase

**A self-hosted Slack bot that turns team conversations into a searchable knowledge graph.**

KnowledgeBase captures learnings, documents, and data from across your tools — Slack threads, SharePoint documents, Azure DevOps work items, external databases, RSS feeds — and connects them in a knowledge graph powered by [Graphiti](https://github.com/getzep/graphiti) + Neo4j. Ask natural-language questions and get AI-synthesized answers grounded in your team's collective knowledge, with source links back to the originals.

Built for teams that lose tribal knowledge in Slack threads and scattered documents.

### Why KnowledgeBase?

- **Knowledge doesn't stay in Slack** — learnings are extracted, linked, and persisted in a graph database
- **Answers cite their sources** — every response includes links back to the original Slack message, SharePoint doc, or wiki page
- **Works where your team already is** — no new apps to adopt, just @mention the bot
- **Self-hosted & private** — runs entirely on your infrastructure via Docker Compose, no data leaves your network
- **Multi-source intelligence** — connects Slack, SharePoint, Azure DevOps, external databases, RSS feeds, and web pages into a single queryable knowledge base

---

## Quick Start

See **[getting-started.md](docs/getting-started.md)** for the full step-by-step guide covering:
- How to create the Slack app and get both tokens
- How to get Anthropic, Google Gemini, and Voyage AI API keys
- How to configure `.env` and run `docker compose up`
- Verification and troubleshooting

### TL;DR

```bash
cp .env.example .env   # fill in the required API keys
docker compose up -d   # starts Neo4j, PostgreSQL, bot, and web dashboard
```

### Development

```bash
pip install -e ".[dev]"
pytest
```

## Key Features

### Core Knowledge
- **Log knowledge** — mention the bot with any fact, insight, or update (also detects implicit saves like "save that" or "remember this")
- **Ask questions** — get AI-synthesized answers with source links and dates
- **Thread conversations** — continue chatting in a thread without @mentioning the bot (stays quiet in multi-person threads)
- **Discover relationships** — "What connects Acme to gateway failures?"
- **Catch up on topics** — get a structured briefing on any subject
- **Learn from threads** — ingest an entire Slack thread (post-mortems, debug sessions)
- **Learn from URLs** — fetch and ingest content from web pages, SharePoint, and DevOps wikis
- **Action points** — extract action items from threads or meeting notes
- **Meeting prep** — auto-generated briefings pulling from all data sources
- **Full CRUD** — list, search, update, and delete learnings
- **Private notes** — DM the bot for learnings only you can query

### Reminders
- **One-time** — `remind me in 2 hours`, `tomorrow`, `next week`
- **Recurring** — `remind me the 12th every month`, `every Monday`, `daily at 9`
- **Channel reminders** — `remind here every Monday about the standup`
- **Manage** — `list reminders`, `cancel reminder <id>`

### Integrations
- **SharePoint sync** — periodically sync documents into the knowledge graph (Word, PDF, Excel, PowerPoint, text). Stale data is automatically cleaned from the graph when documents change.
- **Azure DevOps** — query work items, PRs, and pipelines live; create tasks/bugs; sync wiki pages and Git repo documentation; track sprint goal / Epic progress
- **External databases** — ask natural-language questions against live databases (auto-generated SQL with safety validation)
- **Web monitoring** — monitor RSS feeds, Google News, and web pages for changes with LLM-scored relevance

### Proactive Intelligence
- **Smart thread watcher** — automatically detects valuable threads (decisions, troubleshooting, conclusions) across all channels and suggests saving them with a single reaction
- **Anomaly detection** — scheduled tasks with `--anomaly` flag compare live data against historical baselines and alert only on significant deviations

### Automation
- **Scheduled tasks** — recurring checks against databases, URLs, or the knowledge base with conditional Slack alerts (add `--anomaly` for baseline-aware alerts)
- **Coding tasks** — auto-implement Azure DevOps work items via Claude Code CLI (clone, branch, implement, PR)
- **Document publishing** — generate and publish structured documents to SharePoint with two-way sync
- **Weekly digests** — automatic progress briefings combining merged PRs, new learnings, and goal progress
- **PR review nudges** — daily open PR reminders posted to project channels

## Bot Commands

| Command | Description |
|---|---|
| `@bot <any statement>` | Saves it as a learning |
| `@bot <any question>` | Searches knowledge and returns an AI answer with sources |
| `@bot kb: <question>` | Forces knowledge base search (skips external DB/DevOps) |
| `@bot query crm: <question>` | Explicitly queries a named external database |
| `@bot What connects X to Y?` | Discovers relationships between entities |
| `@bot catch me up on <topic>` | Structured briefing on a topic |
| `@bot prep meeting with <topic>` | Multi-source meeting preparation briefing |
| `@bot learn this thread` | Ingests the current thread |
| `@bot learn from <url>` | Fetches and learns content from a URL |
| `@bot action points` | Extracts action items from a thread |
| `@bot remind me in 2h to ...` | Sets a one-time reminder (DMs you when due) |
| `@bot remind me every Monday ...` | Sets a recurring reminder |
| `@bot remind here daily at 9 ...` | Sets a channel reminder |
| `@bot list reminders` | Shows your active reminders |
| `@bot cancel reminder <id>` | Cancels a reminder |
| `@bot listen here` / `stop listening` | Toggle passive channel listening |
| `@bot list my learnings` | Shows your recent learnings |
| `@bot search learnings about "X"` | Searches learnings by topic |
| `@bot update learning <id> "text"` | Updates a learning |
| `@bot delete learning <id>` | Soft-deletes a learning |
| `@bot create task: Title` | Creates a work item in Azure DevOps |
| `@bot stats` | Knowledge base metrics |
| `@bot sources` | Recently synced documents |
| `@bot goal progress [project]` | Sprint / Epic progress |
| `@bot open prs [project]` | Open pull requests |
| `@bot digest [project]` | Weekly progress briefing |
| `@bot monitor add <url>` | Add a web monitor (auto-detects RSS vs web page) |
| `@bot monitor add search <keywords>` | Monitor Google News |
| `@bot monitor list/check/pause/resume/remove` | Manage monitors |
| `@bot task add db/web/kb <schedule>: <instruction>` | Schedule a recurring check |
| `@bot task list/check/pause/resume/remove/history` | Manage tasks |
| `@bot doc publish <topic> [to <folder>]` | Publish knowledge to SharePoint |
| `@bot export` | Export all learnings as JSON |
| `@bot help` | Shows the help message |
| DM the bot | Same as above, but learnings are private |

## Tech Stack

| Component | Technology |
|---|---|
| Bot framework | [slack-bolt](https://slack.dev/bolt-python/) (Socket Mode — no public URL needed) |
| LLM | Google Gemini (extraction, intent) + Anthropic Claude (synthesis, SQL) with automatic fallback |
| Knowledge graph | [Graphiti](https://github.com/getzep/graphiti) + Neo4j 5 |
| Application DB | PostgreSQL 16 + SQLAlchemy async |
| Embeddings | [Voyage AI](https://www.voyageai.com/) |
| Document sync | SharePoint (Microsoft Graph API), Azure DevOps wikis & repos |
| Web monitoring | RSS/Atom feeds, Google News RSS, web page change detection |
| Web dashboard | FastAPI + HTMX + Jinja2 |
| Scheduler | APScheduler |
| Deployment | Docker Compose |

## Architecture

```
Slack ──> slack-bolt ──> Intent Classifier ──> Handler
                              │
              ┌───────────────┼───────────────┐
              v               v               v
         Learning         Question        Command
              │               │               │
              v               v               v
         Graphiti ←── Graphiti Search    External DB
         + Neo4j      + Claude Synth    Azure DevOps
         + Postgres         │           SharePoint
              │               v               │
              └──────> Slack Reply <───────────┘
```

## Documentation

- [Getting Started](docs/getting-started.md) — full setup guide
- [Architecture](docs/architecture.md) — system design and components
- [Data Model](docs/data-model.md) — Neo4j graph and PostgreSQL schemas
- [User Flows](docs/user-flows.md) — detailed interaction flows
- [Deployment](docs/deployment.md) — Docker Compose reference
- [Coding Tasks](docs/coding-tasks.md) — auto-implementation via Claude Code
- [Document Publishing](docs/document-publishing.md) — SharePoint publishing with two-way sync

## License

MIT
