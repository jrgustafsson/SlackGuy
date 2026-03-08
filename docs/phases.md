# Implementation Phases

## Phase 0: Documentation
- [x] Project overview (docs/README.md)
- [x] Architecture (docs/architecture.md)
- [x] Data model (docs/data-model.md)
- [x] User flows (docs/user-flows.md)
- [x] Deployment guide (docs/deployment.md)

## Phase 1: Foundation + Core Bot (MVP)
- [x] Project scaffolding (pyproject.toml, Docker Compose, config)
- [x] Docker Compose: Neo4j + PostgreSQL + app container
- [x] Graphiti client setup and connection to Neo4j
- [x] Voyage AI embedding client
- [x] Claude API client with prompt templates
- [x] Slack Bolt app with Socket Mode
- [x] Intent classification (learning vs question)
- [x] Ingestion pipeline: @mention -> Graphiti -> PostgreSQL
- [x] Retrieval pipeline: question -> Graphiti search -> Claude answer -> thread reply
- [x] DM handling (private learnings)

## Phase 2: Knowledge Management
- [x] CRUD operations via Slack commands
- [x] Scope/visibility enforcement (global, channel, private)
- [x] Source citations on request ("with sources")
- [x] Feedback mechanism (reaction-based)
- [x] List/search commands

## Phase 3: Advanced Features
- [x] Weekly digest (APScheduler + Slack posting)
- [x] Onboarding/catch-up mode
- [x] Export endpoint (JSON)
- [x] Action points extraction from threads and inline text
- [x] Timed reminders (DM delivery, persisted across restarts)

## Phase 4: Web Dashboard
- [x] FastAPI backend with routes
- [x] HTMX + Jinja2 dashboard pages
- [x] Browse & search learnings
- [x] Analytics view (query log, popular topics, active contributors)
- [x] Admin controls (delete any learning, manage config)

## Phase 5: External Database Querying
- [x] JSON + env var configuration for multiple external databases
- [x] Async connection pool per external DB with statement timeouts
- [x] Schema auto-discovery from information_schema with caching
- [x] LLM-generated SQL (Claude) from natural language + schema context
- [x] SQL safety validation (block writes, sensitive columns, system catalogs, comment stripping, subquery limits)
- [x] Query execution with timeouts and row limits
- [x] Keyword-based routing to auto-detect target database
- [x] Explicit `query <db>: <question>` command for power users
- [x] Answer synthesis combining DB results with optional Graphiti team knowledge
- [x] Retry on SQL errors with error feedback to LLM
- [x] Automatic fallback to knowledge base when DB returns 0 rows

## Phase 6: Document Sync & Cost Optimization
- [x] SharePoint connector (Microsoft Graph API) with periodic sync
- [x] Azure DevOps wiki sync with content hash change detection
- [x] Connector document tracking table (deduplication across restarts)
- [x] Exponential backoff for rate limits, auth error abort
- [x] Source links with dates always included in answers
- [x] `sources` command to view synced documents
- [x] `kb:` prefix to force knowledge base search
- [x] Google Gemini integration for cheapest extraction/intent tasks
- [x] Tiered model strategy (Gemini Flash for bulk, Claude for quality)
- [x] Automatic Gemini fallback when Anthropic usage limits are hit
- [x] Improved intent classification (regex shortcuts for questions, rebalanced LLM prompt)
- [x] Multi-instance support (`BOT_ENV_FILE`, `COMPOSE_PROJECT_NAME`)

## Phase 7: DevOps Integration & Progress Briefing
- [x] Multi-project DevOps queries (PRs, builds, work items across all projects)
- [x] Person filtering in DevOps queries ("Which PRs does Johan have?")
- [x] Project alias mapping (friendly names → DevOps project names via `AZURE_DEVOPS_PROJECT_ALIASES`)
- [x] Project name validation at boot from Azure DevOps API (case-insensitive)
- [x] Create work items from Slack (`create task/bug/issue/user story/feature`)
- [x] Target specific projects in create commands (`create task in Oxiom: Title`)
- [x] Weekly progress briefing combining merged PRs + learnings + entities
- [x] Manual digest trigger (`@bot digest` / `weekly briefing`)
- [x] Per-project scheduled digests to separate Slack channels
- [x] Daily PR review nudges to project channels (weekdays, excludes drafts and PRs < 48h old)
- [x] Updated model defaults to Claude Haiku 4.5 and Sonnet 4.6

## Phase 8: Goal / Epic Tracking
- [x] DevOps client extensions (System.Parent field, sprint items, batch fetch, PR-to-work-item linking)
- [x] Bottom-up Epic discovery (walk sprint items up to ancestor Epics)
- [x] Per-Epic progress computation (done/in-progress/new counts, remaining items)
- [x] Linked PR matching (recently merged PRs mapped to Epics via work item refs)
- [x] Slack command: `goal progress`, `epic status`, `sprint progress` (with optional project filter)
- [x] LLM-generated sprint health summary
- [x] Goal progress section in weekly digests (scheduled and manual)

## Phase 9: Conversation Intelligence & Polish
- [x] Thread conversation continuity (auto-reply without @mention, 3-way conversation detection)
- [x] Thread context passed to LLM for coherent multi-turn answers
- [x] Learning meta-instruction detection ("save that", "remember this") with text stripping
- [x] Unified intent classification (COMMAND_DEFINITIONS as single source of truth, auto-generated LLM prompt)
- [x] Markdown-to-Slack formatting (bold, headers, code blocks converted to mrkdwn)
- [x] Long message splitting (3000-char block limit, 50-block message limit)
- [x] Configurable PR nudge schedule (`PR_NUDGE_DAY` env var with APScheduler syntax)
- [x] Multi-team sprint board support (discover iterations across all teams per project)
- [x] Fix work item API params (httpx query string handling)
- [x] Robust intent defaults (empty LLM → QUESTION, not LEARNING)
- [x] Manual PR status command (`open prs`, `pr status`, `pr nudge`) with project filtering
- [x] Clickable links to PRs, work items, and builds in bot responses
- [x] Git repository documentation sync (selective repos, file pattern filtering, content hash change detection)
- [x] URL learning (`learn from <url>`) with auto-detection for web pages, SharePoint documents, and Azure DevOps wiki/repo files

## Phase 10: Web Monitoring (Competitive Intelligence)
- [x] Source plugins: RSS/Atom feeds (feedparser), Google News RSS search, web page change detection
- [x] Auto-detection of URL type (RSS vs web page) with RSS feed discovery from HTML `<link>` tags
- [x] LLM relevance scoring (Gemini Flash): score, category, summary, is_interesting
- [x] Three-tier processing: ≥0.6 post+ingest, 0.3–0.6 ingest-only, <0.3 skip
- [x] Monitor config persistence in BotConfig table (no JSON config file)
- [x] MonitorItem table for deduplication (content hash + external ID)
- [x] APScheduler integration for periodic checks with runtime add/remove
- [x] Full Slack command suite: add, remove, list, check, pause, resume, channel, interval
- [x] Per-item scoring visibility in `monitor check` output (emoji legend, scores, categories)
- [x] News channel posting with Block Kit formatting (category emoji, title, summary, source)
- [x] robots.txt respect for non-search sources
- [x] Source traceability: web_monitor source type through ingestion → retrieval → citation
