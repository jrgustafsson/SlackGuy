# KnowledgeBase - Team Knowledge Bot

A Slack-based team knowledge bot built for CRM and Tech/IoT teams. Capture customer insights, device debug findings, and operational knowledge — then query it all with natural language.

## Quick Start

See **[getting-started.md](getting-started.md)** for the full step-by-step guide covering:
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

- **Log knowledge** — mention the bot with any fact, insight, or update (also detects implicit saves like "save that" or "remember this")
- **Ask questions** — get AI-synthesized answers with source links and dates
- **Thread conversations** — continue chatting in a thread without @mentioning the bot (stays quiet in 3-way conversations)
- **Force knowledge base** — prefix with `kb:` to skip external DB routing
- **Discover relationships** — "What connects Acme to gateway failures?"
- **Catch up on topics** — get a structured briefing on any subject
- **Learn from threads** — ingest an entire Slack thread (post-mortems, debug sessions)
- **Action points** — extract action items from threads or meeting notes
- **Reminders** — set timed reminders that DM you when due
- **Passive channel listening** — silently capture all messages in a channel (toggle per channel)
- **Query external databases** — ask natural-language questions against live CRM/IoT databases (auto-falls back to knowledge base on 0 results)
- **SharePoint integration** — periodically sync documents from SharePoint into the knowledge graph (supports Word, PDF, Excel, PowerPoint, and plain text)
- **Azure DevOps integration** — query work items, PRs, and pipelines live; create tasks/bugs; filter by project and person; optionally sync wiki pages and Git repo documentation into the knowledge graph
- **Project aliases** — map friendly product names to internal DevOps project names (e.g. Oxiom → globalConnectivity)
- **Full CRUD** — list, search, update, and delete learnings
- **Stats, sources & export** — knowledge base metrics, synced document overview, and JSON export
- **Weekly progress briefing** — automatic summary combining merged PRs, new learnings, and sprint goal progress, grouped by project
- **Goal / Epic progress** — track sprint progress against Azure DevOps Epics (supports multiple sprint boards/teams per project)
- **Per-project digests** — send separate briefings per project to different Slack channels via `DIGEST_PROJECT_CHANNELS`
- **PR review nudges** — daily open PR reminders posted to project channels on weekdays (uses `DIGEST_PROJECT_CHANNELS`)
- **Web monitoring** — monitor RSS feeds, Google News searches, and web pages for changes; auto-detect RSS feeds from HTML pages; LLM-scored relevance posts interesting items to a news channel and ingests everything into the knowledge base
- **Scheduled tasks** — automate recurring checks against databases, URLs, or the knowledge base with conditional Slack alerts (e.g. "every 6h, check if IoT device count is stable")
- **Private notes** — DM the bot for learnings only you can query
- **Web dashboard** *(optional)* — browse, search, and manage knowledge from a browser

## Bot Commands

| Command | Description |
|---|---|
| `@bot <any statement>` | Saves it as a learning |
| `@bot <any question>` | Searches knowledge and returns an AI answer with sources |
| `@bot kb: <question>` | Forces knowledge base search (skips external DB/DevOps) |
| `@bot query crm: <question>` | Explicitly queries a named external database |
| `@bot What connects X to Y?` | Discovers relationships between entities |
| `@bot catch me up on <topic>` | Structured briefing on a topic |
| `@bot learn this thread` | Ingests the current thread (use inside a thread) |
| `@bot learn from <url>` | Fetches and learns content from a URL (web, SharePoint, DevOps) |
| `@bot action points` | Extracts action items from a thread or inline text |
| `@bot remind me in 2h to ...` | Sets a reminder (DMs you when due) |
| `@bot listen here` | Enables passive listening in the current channel |
| `@bot stop listening` | Disables passive listening |
| `@bot list my learnings` | Shows your recent learnings |
| `@bot list learnings about "X"` | Searches learnings by topic |
| `@bot update learning <id> "text"` | Updates a learning |
| `@bot delete learning <id>` | Soft-deletes a learning |
| `@bot create task: Title` | Creates a work item in Azure DevOps |
| `@bot create bug in Oxiom: Title` | Creates a work item in a specific project (alias or real name) |
| `@bot stats` | Shows total, weekly, and personal learning counts |
| `@bot sources` | Shows recently synced documents (SharePoint, Wiki, etc.) |
| `@bot goal progress` | Shows sprint goal progress (Epic completion, PRs, remaining work) |
| `@bot goal progress Oxiom` | Goal progress filtered to a specific project |
| `@bot open prs` | Shows open pull requests across all projects (excludes drafts) |
| `@bot pr status Oxiom` | Open PRs filtered to a specific project |
| `@bot digest` | Weekly progress briefing (merged PRs + learnings + goal progress) |
| `@bot digest Oxiom` | Briefing for a specific project |
| `@bot monitor add <url> [keywords]` | Add a web monitor (auto-detects RSS vs web page) |
| `@bot monitor add search <keywords>` | Monitor Google News for keywords |
| `@bot monitor list` | Show all monitors with status |
| `@bot monitor check [name]` | Trigger immediate check (shows scoring details) |
| `@bot monitor pause/resume <name>` | Pause or resume a monitor |
| `@bot monitor remove <name>` | Remove a monitor |
| `@bot monitor channel #channel` | Set the news posting channel |
| `@bot monitor interval <name> <hours>` | Change check interval |
| `@bot task add db <schedule>: <instruction>` | Schedule a recurring database check |
| `@bot task add web <url> <schedule>: <instruction>` | Schedule a recurring URL check |
| `@bot task add kb <schedule>: <instruction>` | Schedule a recurring knowledge base check |
| `@bot task list` | Show all scheduled tasks |
| `@bot task check <name>` | Run a task immediately |
| `@bot task pause/resume <name>` | Pause or resume a task |
| `@bot task remove <name>` | Remove a task |
| `@bot task history <name>` | Show last 10 runs |
| `@bot task update <name> schedule <sched>` | Change task schedule |
| `@bot task update <name> channel #channel` | Change alert channel |
| `@bot task update <name> instruction: <text>` | Change task instruction |
| `@bot export` | Exports all learnings as JSON |
| `@bot help` | Shows the help message |
| DM the bot | Same as above, but learnings are private |

## Tech Stack

| Component | Technology |
|---|---|
| Slack integration | slack-bolt (Socket Mode) |
| LLM | Google Gemini (extraction, intent) + Anthropic Claude (synthesis, SQL) with automatic fallback |
| Knowledge graph | Graphiti + Neo4j |
| Application DB | PostgreSQL |
| Embeddings | Voyage AI |
| Document sync | SharePoint (Microsoft Graph API), Azure DevOps wikis |
| Web monitoring | RSS/Atom feeds, Google News RSS, web page change detection (feedparser) |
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
