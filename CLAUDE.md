# CLAUDE.md - KnowledgeBase

## Project Overview

Slack-based team knowledge bot for CRM and Tech/IoT use cases. Team members @mention the bot or DM it to add learnings; ask natural-language questions to get AI-synthesized answers grounded in the team's collective knowledge. Self-hosted via Docker Compose.

## Tech Stack

| Component | Technology |
|---|---|
| Bot framework | `slack-bolt` with Socket Mode (no public URL needed) |
| LLM | Google Gemini (intent, extraction) + Anthropic Claude (synthesis, SQL) with auto-fallback |
| Embeddings | Voyage AI (`voyage-3`) |
| Knowledge graph | Graphiti (`graphiti-core`) + Neo4j 5 Community |
| Application DB | PostgreSQL 16 + SQLAlchemy async (`asyncpg`) |
| Document sync | SharePoint (Microsoft Graph API), Azure DevOps wikis |
| Web monitoring | RSS/Atom feeds, Google News RSS, web page change detection (`feedparser`) |
| Web dashboard | FastAPI + Jinja2 + HTMX (optional, behind Docker profile `web`) |
| Scheduler | APScheduler (weekly digest, connector sync, wiki sync, monitor checks, scheduled tasks) |
| Deployment | Docker Compose (neo4j + postgres + bot + optional web) |

## Project Structure

```
.claude/
  agents/
    project-leader.md    # Plans work, selects specialists, signs off on completed implementations
    embedded-specialist.md # C/C++, RTOS, firmware, IoT protocols, hardware interfaces
    quality-assurance.md # Code review, testing, security review, fixes minor issues
    devops-engineer.md   # CI/CD, Docker, IaC, deployment automation
    frontend-specialist.md # React, Vue, Angular, HTML/CSS, accessibility
    typescript-specialist.md # TypeScript/JS, Node.js, type system, API design
src/
  main.py              # Entry point: logging setup, init, start bot
  config.py            # Pydantic Settings (all env vars)
  async_loop.py        # Shared async event loop for sync->async bridging
  slack/
    app.py             # Slack Bolt app creation (Socket Mode)
    handlers.py        # Event handlers (@mention, DM, passive listen, commands)
    formatters.py      # Block Kit message formatting, help text
  knowledge/
    intent.py          # Intent classification (COMMAND_DEFINITIONS + regex + LLM fallback)
    ingestion.py       # Learning ingestion -> Graphiti + PostgreSQL
    retrieval.py       # Search Graphiti + Claude answer synthesis + source links
    crud.py            # Update, delete, list, export, stats
    goals.py           # Sprint goal/Epic progress tracking from Azure DevOps
    listening.py       # Per-channel passive listening state (bot_config table)
    actions.py         # Action point extraction from threads/text
    followup.py        # Follow-up question generation after thread learning
    thread_watcher.py  # Proactive thread scanner: detect valuable threads, suggest saving
    meeting_prep.py    # Meeting prep briefing from all data sources
    url_learning.py    # Fetch and ingest content from URLs (web, SharePoint, DevOps)
    reminders.py       # Reminders: one-shot + recurring (monthly/weekly/daily), DM or channel delivery
    publish.py         # Publish knowledge as markdown docs to SharePoint (gather, synthesize, upload)
    publish_handler.py # Slack command handler (doc publish/list/refresh/auto/remove)
  tasks/
    config.py          # TaskConfig dataclass, BotConfig CRUD (prefix 'scheduled_task:')
    parser.py          # Parse schedule strings -> APScheduler trigger params
    pipeline.py        # Execute task: gather data -> LLM analyze -> conditional post -> record
    scheduler.py       # APScheduler integration (interval + cron triggers)
    handler.py         # Slack command handler (add/list/check/pause/resume/remove/update)
  monitors/
    config.py          # MonitorConfig dataclass, BotConfig CRUD (save/load/delete)
    discovery.py       # Auto-detect URL type (RSS vs HTML) and discover RSS feeds from pages
    pipeline.py        # Fetch -> dedupe -> LLM score -> ingest -> post to Slack
    scheduler.py       # APScheduler integration for periodic monitor checks
    handler.py         # Slack command handler (add/remove/list/check/pause/resume)
    sources/           # Plugin sources: rss.py, google_news.py, web_page.py
  llm/
    client.py          # Anthropic + Gemini client with auto-fallback routing, LLMResponse
    tracking.py        # Token usage recording helpers (record_usage, record_usage_sync)
    prompts.py         # Prompt templates
  graph/
    client.py          # Graphiti client setup + Neo4j connection
    queries.py         # Custom graph queries
  db/
    database.py        # PostgreSQL connection + session factory
    models.py          # SQLAlchemy models (Learning, QueryLog, Reminder, ConnectorDocument, BotConfig, MonitorItem, CodingRun)
    migrations/        # Alembic migrations
  connectors/
    config.py          # Load connector configs from JSON + env vars
    sharepoint.py      # SharePoint Microsoft Graph API client
    parser.py          # Document parsing (Word, PDF, Excel, PowerPoint, text)
    sync.py            # Sync orchestration with rate limiting
    scheduler.py       # APScheduler integration for periodic sync
  coding/
    agents.py          # Agent loading, plan/review parsing, prompt builders, phase orchestration
    config.py          # CodingTaskConfig dataclass, BotConfig CRUD (prefix 'coding_task:')
    git_ops.py         # Clone, fetch, worktree create/remove, commit, push
    runner.py          # Claude Code CLI subprocess with timeout/output capture + resume + agent support
    classifier.py      # Classify Claude Code output as complete/has_questions/error
    pipeline.py        # Multi-agent pipeline: plan -> execute -> review -> sign-off -> PR
    cleanup.py         # Stale interactive session cleanup job
    scheduler.py       # APScheduler integration for periodic polling + session cleanup
    handler.py         # Slack command handler (add/list/run/pause/resume/remove/history/repos/sessions/cancel)
  devops/
    config.py          # Azure DevOps configuration + project aliases
    client.py          # DevOps REST API client (queries, create/update work items, create PRs)
    queries.py         # Live queries (work items, PRs, pipelines) with person/project filtering
    handler.py         # DevOps question handler with LLM synthesis
    wiki_sync.py       # Periodic wiki page sync with change detection
    repo_sync.py       # Periodic Git repo documentation sync with change detection
  scheduler/
    jobs.py            # Weekly digest, per-project digests, PR review nudges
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
- **LLM model routing**: Models prefixed with `gemini-` route to Google, everything else to Anthropic. Auto-fallback to Gemini on Anthropic usage limits. Configured via `INTENT_MODEL`, `EXTRACTION_MODEL`, `SCORING_MODEL`, `SYNTHESIS_MODEL`, `SQL_MODEL`.
- **Intent classification**: `COMMAND_DEFINITIONS` dict in `intent.py` is the single source of truth for all commands — regex patterns, descriptions, and examples. Regex matching runs first for known commands and common question patterns, then LLM fallback classifies ambiguous messages against the full command list (auto-generated from `COMMAND_DEFINITIONS`). Biased toward QUESTION when uncertain.
- **Learning meta-instruction detection**: Messages like "Acme uses billing X, can you save that?" are detected by `LEARNING_META_RE` before the question-mark shortcut runs, so they're classified as LEARNING. The meta-instruction ("can you save that?") is stripped before ingestion via `strip_learning_meta()`.
- **Thread conversation continuity**: In threads where the bot has already replied, it auto-responds to follow-up messages without requiring @mention — but only if at most 1 human user is in the thread (avoids interrupting 3-way conversations). Thread context (prior messages) is passed to the LLM for coherent multi-turn answers.
- **Scoping**: Learnings are `global` (channel @mention), `channel`-scoped, or `private` (DM). Ingestion assigns a `group_id` per scope (`global`, `user_{id}`, `channel_{id}`). Retrieval builds a `group_ids` list via `_build_group_ids(user_id, channel_id)` so each search only sees allowed groups. System-level searches (meeting prep, tasks, DevOps handler) pass `group_ids=["global"]`.
- **Passive listening**: Channels where `listen here` was invoked silently ingest all messages. State stored in `bot_config` table with key prefix `listen_channel:`.
- **Thread learning**: `learn this thread` fetches full thread via Slack API and ingests all messages as a single episode. After ingestion, the bot generates 2-3 contextual follow-up questions (via `generate_follow_up_questions()`) to encourage adding more detail. Follow-ups only appear for threads with ≥3 messages and only when the LLM detects information gaps (`has_gaps: true`). User replies are classified as regular LEARNINGs — no infinite loop.
- **Meeting prep**: `prep meeting with <topic>` generates a structured briefing by gathering data from all sources in parallel (KB, CRM/external DB, Azure DevOps, web monitors) via `asyncio.gather()`, then synthesizing with the LLM. Sections: Overview, Recent Activity, Open Items, News & Mentions, Suggested Talking Points. Gracefully skips sections when sources are unavailable.
- **URL learning**: `learn from <url>` auto-detects URL type (DevOps wiki/repo, SharePoint, web) and fetches content via the appropriate API. SharePoint URLs authenticate via Graph API shares endpoint using existing connector credentials. DevOps URLs use the DevOps client. Web URLs use plain HTTP with HTML stripping. Source URL is preserved on the learning for citations.
- **Reminders**: One-shot (`remind me in 2 hours`, `tomorrow`, `next week`, `next month`) and recurring (`remind me the 12th every month`, `every Monday`, `daily at 9`). Target: `remind me` sends DM, `remind here`/`remind channel`/`remind everyone` posts to the channel. Recurring uses APScheduler cron triggers; one-shot uses date triggers. Optional `at HH:MM` for time of day (default 09:00 UTC). Recurrence stored in `recurrence` column (e.g., `monthly:12:09:00`), target in `target` column (`dm`|`channel`). Management: `list reminders`, `cancel reminder <short-id>`. Pending reminders reloaded from DB on startup.
- **Slack formatting**: LLM output is converted from GitHub markdown to Slack mrkdwn: `**bold**` → `*bold*`, `### Header` → `*Header*`, language identifiers stripped from fenced code blocks. Long messages are split into multiple section blocks (3000-char Slack limit per block, 50-block limit per message).
- **External DB querying**: Questions auto-route to external databases via keyword matching. Claude generates read-only SQL from schema + question. Falls back to knowledge base on 0 rows. Safety layers: SQL validation, sensitive column blocking, timeouts, row limits. Config via `external_databases.json` + env vars; silently disabled when missing.
- **kb: prefix**: Forces knowledge base search, bypassing external DB and DevOps routing.
- **Source links**: All answers include source links with dates (Slack messages, SharePoint docs, DevOps wiki pages).
- **Document sync**: SharePoint, DevOps wikis, and Git repo docs sync periodically via APScheduler. Content hash change detection, exponential backoff for rate limits, auth error abort. Sync state tracked in `connector_documents` table. When a document changes, old Graphiti episodes are removed from Neo4j via `remove_episodes()` before re-ingestion — this ensures stale facts (old stock levels, outdated CRM data) don't persist in the graph. For volatile data (CRM, stock levels), configure a separate connector with shorter `SYNC_INTERVAL_HOURS` (e.g., 1h).
- **Azure DevOps**: Multi-project queries (PRs, builds, work items) with clickable links, person filtering, work item creation. `open prs` / `pr status` command for quick PR overview. Project aliases map friendly names to DevOps names (`AZURE_DEVOPS_PROJECT_ALIASES=Oxiom:globalConnectivity`). Real project names validated at boot from the API.
- **Weekly progress briefing**: Combines merged PRs (all projects) with new learnings. Scheduled or triggered manually via `@bot digest` / `@bot digest Oxiom`. Per-project digests to separate channels via `DIGEST_PROJECT_CHANNELS=Oxiom:C0123ABC`. Project-scoped digests filter learnings by project name, aliases, and source URL patterns.
- **PR review nudges**: Daily open PR reminders posted to project channels. Uses `DIGEST_PROJECT_CHANNELS` mapping to route nudges to the correct Slack channel per project. Configurable via `PR_NUDGE_DAY` (default `mon-fri`), `PR_NUDGE_HOUR`/`PR_NUDGE_MINUTE`. Excludes drafts and PRs younger than `PR_NUDGE_MIN_AGE_HOURS` (default 48h).
- **Goal/Epic tracking**: `goal progress` discovers current iterations across all teams in each project (supports multiple sprint boards), fetches sprint items, walks up parent chains to find ancestor Epics, counts completion, and links merged PRs. No local DB table — Azure DevOps is the source of truth. Also included in weekly digests.
- **Web monitoring**: Competitive intelligence via RSS feeds, Google News RSS searches, and web page change detection. `monitor add <url>` auto-detects whether a URL is an RSS feed or a web page; for web pages it also parses `<link>` tags to discover and add RSS feeds automatically. `monitor add search <keywords>` monitors Google News. Managed via Slack commands (`monitor add/remove/list/check/pause/resume`). Pipeline: fetch items → deduplicate via `monitor_items` table → LLM relevance scoring (Gemini Flash) → ingest as learning (score ≥ 0.3) → post to news channel (score ≥ 0.6). Monitor configs stored in `BotConfig` table with `monitor_feed:` prefix. News channel set via `MONITOR_NEWS_CHANNEL` env var or `monitor channel #channel` Slack command (BotConfig overrides env var). Respects `robots.txt`, uses browser User-Agent. Source provenance preserved: `source_type="web_monitor"`, `source_url` = article URL, `author_name` = feed/publication name.
- **Smart thread watcher**: Proactive scanner that runs every 2 hours across all channels the bot is a member of. Finds threads with 5+ replies, evaluates them via LLM for knowledge value (decisions, troubleshooting, how-tos), and posts a suggestion: "React with :white_check_mark: to save it." On reaction, the thread is ingested as a single coherent episode (preserving cross-message relationships). Evaluated thread state tracked in BotConfig with `thread_watched:` prefix (auto-cleaned after 7 days). Module: `src/knowledge/thread_watcher.py`.
- **Scheduled tasks**: Recurring automated checks via `task add db/web/kb <schedule>: <instruction> [-> #channel]`. Three task types: `db` (query external databases), `web` (fetch URL content), `kb` (search knowledge base). Each run gathers data, sends it through LLM analysis (Gemini Flash, `task_analysis` operation), and conditionally posts alerts to Slack based on `should_alert` from the LLM. Supports interval (`every 5m/6h/2d`) and cron (`daily 09:00`, `weekdays 14:00`, `cron ...`) schedules. Anomaly detection mode (`--anomaly` flag) compares current data against recent run history (last 10 `task_runs` summaries) and alerts on significant deviations — the LLM does the anomaly detection using historical context. Task configs stored in `BotConfig` with `scheduled_task:` prefix. Execution history in `task_runs` table (auto-cleaned after 30 days). Commands: `task add/list/check/pause/resume/remove/history`, `task update <name> schedule/channel/instruction`. Staggered boot (5-35 min after startup).
- **Coding tasks (multi-agent pipeline)**: Auto-implement Azure DevOps work items via a 4-phase Claude Code agent pipeline. `code add <project>/<repo> [tag:autocode] <schedule>:` sets up periodic polling for tagged work items. **Pipeline phases**: (1) *Project Leader* agent explores the codebase and creates a structured implementation plan, selecting the best specialist agent; (2) *Specialist* agent (embedded-specialist, devops-engineer, frontend-specialist, or typescript-specialist) executes the plan; (3) *Quality Assurance* agent reviews all changes, runs tests, and fixes minor issues; (4) *Project Leader* agent signs off on the final result. Agent definitions live in `.claude/agents/` as markdown files (usable both in the automated pipeline and interactively via Claude Code). Agents are copied into each worktree before execution and cleaned up before commit. The Project Leader outputs a JSON plan block with specialist selection, steps, files, risks, and testing strategy. QA outputs a review verdict with quality score, issues, and fixes. Both sign-offs are included in the PR description. Safety: worktree isolation (never touches default branch), `--allowedTools` restricts Claude Code to file edits + read-only git + test runners (secrets stripped from subprocess env), draft PRs (human review required), semaphore concurrency control, subprocess timeout + cleanup. Configs stored in `BotConfig` with `coding_task:` prefix. Execution history in `coding_runs` table (auto-cleaned after 30 days). Commands: `code add/list/run/pause/resume/remove/history/repos/sessions/cancel`. Branches: `autocode/<wi-id>-<slug>`. Requires: Azure DevOps credentials (PAT or service principal) with Code (Read & Write) scope, git, Node.js, `@anthropic-ai/claude-code` (installed in Docker image). Cloned repos persist in `git_repos` named volume. Full docs: `docs/coding-tasks.md`.
- **Interactive coding sessions**: `code run <name> #WI --interactive` starts a conversational coding session in a Slack thread. Uses the same multi-agent pipeline: Project Leader plans first, then the specialist executes (with the plan posted to the Slack thread for visibility). If the specialist has questions, the worktree persists and the session enters `waiting_for_reply` state. Developer replies in the thread resume the session. After execution completes (all questions resolved), QA review and Project Leader sign-off run automatically before finalization. Session state saved to `coding_runs` (columns: `session_id`, `conversation_state`, `slack_channel_id`, `slack_thread_ts`, `worktree_path`, `iteration_count`, `last_activity_at`). Commands in thread: reply text = resume, "create PR" / "looks good" = finalize (commit/push/PR), "cancel" / "abort" = cleanup + reset WI. Semaphore only held during active Claude Code execution, released while waiting. Stale sessions auto-cleaned hourly (default 24h timeout via `CODING_SESSION_TIMEOUT_HOURS`). KB context fetched via Graphiti search (`group_ids=["global"]`), toggle via `CODING_KB_CONTEXT_ENABLED`.
- **Document publishing**: Collaborative SharePoint document publishing via `doc publish <topic> [to <folder>]`. Bot generates structured markdown documents from knowledge base (Graphiti search + LLM synthesis) and uploads to a dedicated SharePoint document library (`PUBLISH_DRIVE_ID`). Two-way sync: humans can edit published docs on SharePoint, and edits are ingested back via a dedicated drive sync job (every `PUBLISH_SYNC_INTERVAL_MINUTES`, default 30m). Loop prevention: bot tracks `content_hash` in `published_documents` table; during sync, unchanged bot output is skipped, but human edits (different hash) are ingested. Any `.md` file placed in the drive by humans is also ingested. Commands: `doc publish/list/refresh/auto/remove`. Auto-refresh: `doc auto <topic> every Nh` enables periodic re-generation. Requires `Sites.Selected` permission on the app registration with write access granted to the target site. Config: `PUBLISH_DRIVE_ID`, `PUBLISH_FOLDER`, `PUBLISH_SYNC_INTERVAL_MINUTES`. Tracked operation: `doc_generation`.
- **Token usage tracking**: Every `chat()`/`achat()` call can be tagged with `operation=` to record token counts (input, output, cached) in the `token_usage` PostgreSQL table. `LLMResponse(str)` subclass carries metadata transparently — all existing call sites work unchanged. Graphiti's internal LLM calls (entity extraction, dedup, edge creation) are also tracked via `token_tracker.get_total_usage()` delta snapshots around each `add_episode()`, recorded as `graphiti:<source>` operations. Tracked operations: `intent`, `query_synthesis`, `relationship_query`, `catchup`, `db_synthesis`, `translation`, `followup`, `action_points`, `meeting_prep`, `monitor_score`, `sql_gen`, `devops_synthesis`, `digest`, `goal_summary`, `task_analysis`, `graphiti:slack`, `graphiti:sharepoint`, `graphiti:azure_devops`, `graphiti:web_monitor`. Cost warnings logged when individual calls exceed 5000 total tokens, when ingestions split into >3 chunks, or when monitors have >10 new items. Web dashboard (`/analytics`) shows aggregate stats by period, operation, and model.

## Docker Compose

- Databases use **named volumes** (`neo4j_data`, `pg_data`, `git_repos`, `claude_auth`) — avoids Linux permission issues with bind mounts. `COMPOSE_PROJECT_NAME` automatically prefixes volumes for multi-instance isolation.
- No service ports are exposed to the host — all inter-service communication uses Docker internal DNS. Remote access via SSH tunnel to container IPs (see `docs/remote-view.md`).
- Web dashboard starts automatically with `docker compose up -d` (no profile needed). Its port is not exposed to the host — access via SSH tunnel to the container IP (see `docs/remote-view.md`).
- Application logs bind-mounted to `./logs/bot/` and `./logs/web/` with `RotatingFileHandler` (5 x 10 MB).
- Docker log rotation configured via `x-logging` YAML anchor (json-file driver, 5 x 10 MB).
- Multi-instance: use `BOT_ENV_FILE=.env.teamX docker compose --env-file .env.teamX up -d` with unique `COMPOSE_PROJECT_NAME` per instance.

## Known Gotchas

- **Neo4j property warnings**: On fresh Graphiti graphs, Neo4j warns about missing `episodes` and `fact_embedding` properties. These are harmless — suppressed via `logging.getLogger("neo4j.notifications").setLevel(logging.ERROR)`.
- **Alembic logging hijack**: Alembic's `fileConfig()` replaces the root logger. Fixed by passing `skip_logging_config=True` via config attributes when running programmatically.
- **`--env-file` scope**: `docker compose --env-file .env.x` must be on every command (build, up, down, logs). Running `docker compose build && docker compose --env-file .env.x up` won't pass the env file to build.
- **Linux bind mount permissions**: Neo4j (uid 7474) and Postgres (uid 999) can't write to host directories owned by other users. That's why databases use named volumes, not bind mounts.
- **Port conflicts with multi-instance**: No service ports are exposed to the host. Each instance is isolated by `COMPOSE_PROJECT_NAME`.
- **SharePoint SITE_IDS**: Site IDs contain commas (`hostname,siteGuid,webGuid`), so multiple site IDs use semicolons as delimiter.
- **Gemini model availability**: Google periodically retires preview models. If extraction fails with 404, update the model name in config.

## Environment Variables

Required: `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `ANTHROPIC_API_KEY`, `VOYAGE_API_KEY`

Recommended: `GOOGLE_API_KEY` (enables cheap Gemini models for intent/extraction)

Optional: `NEO4J_PASSWORD`, `DB_PASSWORD`, `DIGEST_CHANNEL_ID`, `DIGEST_CRON_DAY`, `DIGEST_CRON_HOUR`, `DIGEST_PROJECT_CHANNELS`, `PR_NUDGE_DAY`, `PR_NUDGE_HOUR`, `PR_NUDGE_MINUTE`, `MONITOR_NEWS_CHANNEL`, `MONITOR_DEFAULT_INTERVAL_HOURS`, `COMPOSE_PROJECT_NAME`, `EXTERNAL_DB_CONFIG_PATH`, `EXT_DB_<NAME>_URL`, `CONNECTOR_<NAME>_*`, `AZURE_DEVOPS_*`, `CODING_CLAUDE_AUTH`, `CODING_REPOS_DIR`, `CODING_DEFAULT_TIMEOUT_MINUTES`, `CODING_MAX_CONCURRENT`, `CODING_ALLOWED_TOOLS`, `CODING_INTERACTIVE_DEFAULT`, `CODING_SESSION_TIMEOUT_HOURS`, `CODING_KB_CONTEXT_ENABLED`, `PUBLISH_DRIVE_ID`, `PUBLISH_FOLDER`, `PUBLISH_SYNC_INTERVAL_MINUTES`

See `.env.example` for full reference.

## Development

- Python 3.11+, ruff for linting (line-length 100)
- Tests: `pytest` with `pytest-asyncio` (auto mode)
- Alembic migrations run automatically on startup via `init_db()`. Migrations are idempotent (safe to re-run). `create_all` handles new tables, `alembic upgrade head` handles schema changes to existing tables.

## Commit Convention

All commits must use **brief, single-sentence messages**. No co-authored-by lines. No multi-line descriptions. Example: `Add passive channel listening feature`

## New Feature Checklist

When adding a new command or feature, always update **all** of these:
1. `src/knowledge/intent.py` — Add to `COMMAND_DEFINITIONS` (patterns, description, examples) and `_COMMAND_KEYWORD_RE`
2. `src/slack/handlers.py` — Add regex, dispatch case, and handler function
3. `src/slack/formatters.py` — Add section to `help_blocks()`
4. `src/llm/prompts.py` — Add system/user prompt constants if LLM is involved
5. `CLAUDE.md` — Update project structure and key patterns sections
