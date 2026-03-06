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
