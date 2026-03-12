# Architecture

## System Overview

```
Slack Users
    |
  @mention / DM / query
    |
Slack Bolt App (Socket Mode)
    |
    +-- Intent Classifier (Gemini Flash — regex shortcut for common patterns)
    |       |
    |       +-- Learning --> Graphiti add_episode() --> Neo4j
    |       |                                      +-> PostgreSQL
    |       +-- Question --> Router
    |       |       +-- kb: prefix ---------> Knowledge base search --> Synthesis --> Reply
    |       |       +-- External DB match --> SQL gen --> Execute
    |       |       |       +-- rows > 0 --> Synthesis --> Reply
    |       |       |       +-- 0 rows ----> Fall through to knowledge base
    |       |       +-- DevOps match ------> Azure DevOps API --> Synthesis --> Reply
    |       |       +-- No match ----------> Knowledge base search --> Synthesis --> Reply
    |       +-- Command  --> CRUD / stats / sources / digest / create work item / reminders
    |
    +-- Document sync (SharePoint, DevOps wikis — periodic via APScheduler)
    +-- Web monitors (RSS feeds, Google News, web pages — periodic via APScheduler)
    +-- Scheduled tasks (DB/web/KB checks — periodic via APScheduler)
    +-- External DB connections (CRM, IoT, etc.)
    +-- APScheduler (weekly digest, connector sync, wiki sync, monitor checks, scheduled tasks)
    +-- FastAPI Web Dashboard
```

## LLM Model Routing

KnowledgeBase uses a tiered model strategy to minimize cost while maintaining quality:

| Task | Default model | Provider | Fallback |
|------|---------------|----------|----------|
| Intent classification | `gemini-2.5-flash` | Google | — |
| Entity extraction (Graphiti) | `gemini-2.5-flash` | Google | — |
| SQL generation | `claude-haiku-4-5` | Anthropic | Gemini on usage limit |
| User-facing synthesis | `claude-sonnet-4-6` | Anthropic | Gemini on usage limit |

All Anthropic calls automatically fall back to Gemini when API usage limits are hit. Model routing is based on the model name prefix: `gemini-*` routes to Google, everything else to Anthropic.

Models are configurable via env vars: `INTENT_MODEL`, `EXTRACTION_MODEL`, `SYNTHESIS_MODEL`, `SQL_MODEL`.

## Components

### Slack Bot (src/slack/)
- **Socket Mode**: WebSocket connection, no public URL needed
- Handles @mentions in channels and DMs
- Thread-based replies

### Intent Classification (src/knowledge/intent.py)
- Regex-based command detection (fast path — covers all commands, common question patterns, and `?` suffix)
- Gemini Flash for learning vs question classification (LLM fallback for ambiguous messages)
- Bias toward QUESTION when uncertain (safer to search than to store a query as a fact)

### Knowledge Graph (src/graph/)
- **Graphiti**: Automatic entity/relationship extraction from text (powered by Gemini Flash)
- **Neo4j**: Graph storage with Cypher queries
- Episodes (learnings) decomposed into entities + facts + relationships

### Retrieval (src/knowledge/retrieval.py)
- Graphiti hybrid search (vector + graph)
- Claude Sonnet for answer synthesis
- Source links with dates always included in answers
- Relationship discovery via graph traversal
- Topic catch-up briefings

### PostgreSQL (src/db/)
- Learning metadata (CRUD operations)
- Query logs (analytics)
- Bot configuration (listening state)
- Reminders (scheduled DMs)
- Connector documents (sync state tracking)

### External Database Querying (src/external_db/)
- **Config**: JSON-based database definitions + env var connection strings
- **Schema discovery**: Auto-discovers tables/columns from `information_schema`, caches 6 hours
- **SQL generation**: Claude generates read-only SELECT queries from natural language + schema
- **SQL validation**: Blocks writes, sensitive columns, system catalogs, enforces LIMIT, strips comments
- **Executor**: Async query execution with timeouts and row limits
- **Router**: Keyword matching to auto-detect which database to query
- **Fallback**: Returns to knowledge base search when DB query returns 0 rows

### Document Sync (src/connectors/, src/devops/)
- **SharePoint**: Periodic sync via Microsoft Graph API (Word, PDF, Excel, PowerPoint, plain text)
- **Azure DevOps**: Live queries for work items/PRs/pipelines + periodic wiki page sync + work item creation
- **Project aliases**: Map friendly product names to DevOps project names (e.g. `Oxiom` → `globalConnectivity`). Resolved at boot from the API, case-insensitive matching throughout.
- **Multi-project queries**: PRs, builds, and work items are fetched across all configured projects, with optional filtering by person name and project
- **Change detection**: Content hash (SHA-256) to skip unchanged documents
- **Rate limiting**: Exponential backoff with auth error abort
- **Sync state**: `connector_documents` table tracks what's been synced

### Weekly Progress Briefing (src/scheduler/jobs.py)
- Combines merged PRs (past 7 days, all projects) with new learnings and entity discoveries
- LLM synthesizes into a cohesive summary grouped by project (using display names from aliases)
- Scheduled via `DIGEST_CHANNEL_ID` + `DIGEST_CRON_DAY` + `DIGEST_CRON_HOUR`
- Can also be triggered manually with `@bot digest`

### Web Monitoring (src/monitors/)
- **Sources**: RSS/Atom feeds (`feedparser`), Google News RSS search, web page change detection
- **Auto-detection**: URLs are fetched and classified as RSS or web page; RSS `<link>` tags are discovered from HTML pages
- **Pipeline**: fetch → deduplicate (content hash) → LLM relevance scoring (Gemini Flash) → ingest as learning → post to news channel
- **Scoring tiers**: ≥0.6 + interesting → post + ingest, 0.3–0.6 → ingest only, <0.3 → skip
- **Categories**: hiring, product_launch, partnership, acquisition, funding, competitor_move, industry_news, regulatory, other
- **Config storage**: `BotConfig` table with `monitor_feed:` key prefix — managed entirely via Slack commands
- **Scheduling**: APScheduler interval jobs per monitor, configurable check frequency
- **robots.txt**: Respected for all non-search sources (cached per domain)

### Scheduled Tasks (src/tasks/)
- **Task types**: `db` (query external databases), `web` (fetch URL content), `kb` (search knowledge base)
- **Schedule parsing**: Supports `every 5m/6h/2d`, `daily [at] HH:MM`, `weekdays [at] HH:MM`, raw `cron` expressions
- **Pipeline**: gather data (per type) → LLM analysis (Gemini Flash) → conditional Slack alert → record to `task_runs` table
- **LLM analysis**: Returns `should_alert`, `summary`, `severity` (info/warning/critical), and `details` — defaults to no alert unless there's a clear signal
- **Config storage**: `BotConfig` table with `scheduled_task:` key prefix — managed entirely via Slack commands
- **Scheduling**: APScheduler with both interval and cron triggers, staggered boot (5–35 min after startup)
- **History**: Execution history stored in `task_runs` table, auto-cleaned after 30 days
- **Error handling**: Failures are logged and recorded but don't post alerts (avoids spam); next run retries automatically

### Token Usage Tracking (src/llm/tracking.py, src/graph/client.py)
- Every LLM call via `chat()`/`achat()` can be tagged with an `operation` name
- Token counts (input, output, cached) are recorded to `token_usage` table per call
- Graphiti's internal LLM calls (entity extraction, dedup, edge creation) are tracked via `token_tracker.get_total_usage()` delta snapshots around each `add_episode()`, recorded as `graphiti:<source>` operations
- Cost warnings logged when individual calls exceed 5000 total tokens or 2000 output tokens
- Large ingestion warnings logged when content splits into >3 chunks (each triggers expensive Graphiti extraction)
- Monitor pipeline logs per-article token costs with Graphiti estimates
- Web dashboard shows aggregated stats by period, operation, and model

Direct operations: `intent`, `query_synthesis`, `relationship_query`, `catchup`, `db_synthesis`, `translation`, `followup`, `action_points`, `meeting_prep`, `monitor_score`, `task_analysis`, `sql_gen`, `devops_synthesis`, `digest`, `goal_summary`

Graphiti operations: `graphiti:slack`, `graphiti:sharepoint`, `graphiti:azure_devops`, `graphiti:web_monitor`

### Web Dashboard (src/web/)
- FastAPI + Jinja2 + HTMX
- Browse/search learnings
- Analytics (query stats, contributors, LLM token usage)
- Admin (config, export)
