# User Flows

## Adding a Learning

```
User: @KnowledgeBot Acme Corp switched to quarterly billing, needs PDF invoices
Bot: [processing indicator]
Bot: Got it! Learned: Acme Corp switched to quarterly billing...
     ID: abc-123 | Scope: global
```

**What happens:**
1. Intent classifier detects LEARNING (regex or Gemini Flash)
2. Graphiti extracts entities (Acme Corp, quarterly billing, PDF invoices)
3. Creates entity nodes and relationships in Neo4j
4. Stores metadata in PostgreSQL
5. Confirms in thread

## Asking a Question

```
User: @KnowledgeBot What's Acme's billing setup?
Bot: [searching the knowledge base]
Bot: Acme Corp uses quarterly billing and requires PDF invoices.
     Sources:
     - :speech_balloon: View message (2025-01-15)
     - :page_facing_up: SharePoint document (2025-01-10)
```

Source links with dates are always included in answers so users can verify and trace information back to the original source.

### Forcing knowledge base search

Use `kb:` to skip external database and DevOps routing — useful when your question contains keywords that match an external DB but you want historic/static knowledge:

```
User: @KnowledgeBot kb: what is component J4 on the asset tracker v3?
Bot: [searching the knowledge base]
Bot: Component J4 on the Asset Tracker v3 is a GPS module...
```

## Discovering Relationships

```
User: @KnowledgeBot What connects Acme to gateway failures?
Bot: [searching for connections]
Bot: Acme reported connectivity issues with gateway GW-04 after the v2.0 firmware update...
```

## Catching Up on a Topic

```
User: @KnowledgeBot catch me up on OTA update issues
Bot: [preparing briefing]
Bot: ## OTA Update Issues
     ### Firmware v2.1
     - Sensor GW-04 drops MQTT connection when firmware < 2.1
     - Fix deployed 2025-01-20, confirmed by @eve
     ### Rollback procedure
     ...

     *Sources:*
     - :page_facing_up: Firmware Guide (2025-01-18)
     - :speech_balloon: View message (2025-01-20)
```

## Thread Conversations

Once the bot replies in a thread, you can continue the conversation without @mentioning it — just type naturally:

```
User: @KnowledgeBot What's Acme's billing setup?
Bot: Acme Corp uses quarterly billing and requires PDF invoices.

User (same thread, no @mention): When did they switch?
Bot: They switched to quarterly billing on 2025-01-15.

User (same thread): Who made that change?
Bot: The change was reported by Alice on 2025-01-15.
```

**How it works:**
- The bot checks if it already participated in the thread
- If yes, and the thread has at most 1 human user, the bot auto-replies
- If 2+ humans are in the thread (3-way conversation), the bot stays quiet to avoid interrupting
- Thread context (prior messages) is passed to the LLM for coherent follow-ups

## Implicit Learnings

You can share a fact and ask the bot to remember it in one message:

```
User: @KnowledgeBot Acme uses quarterly billing, can you save that?
Bot: Got it! Learned: Acme uses quarterly billing
     ID: abc-123 | Scope: global

User: @KnowledgeBot The deploy runs at 3am — please remember this
Bot: Got it! Learned: The deploy runs at 3am
     ID: def-456 | Scope: global
```

The bot detects trailing meta-instructions like "can you save that?", "please remember this", "add this to the knowledge base" and strips them before saving. This prevents accidental question classification from the trailing `?`.

## Learning from a Thread

Use inside any Slack thread to ingest the entire conversation:
```
User (in thread): @KnowledgeBot learn this thread
Bot: [reading thread and processing]
Bot: Got it! Thread with 8 messages
     ID: def-456 | Scope: global
```

Great for capturing post-mortems, debug sessions, and customer call notes.

## Learning from a URL

Fetch and ingest content from any URL — web pages, SharePoint documents, or Azure DevOps wiki/repo files:

```
User: @KnowledgeBot learn from https://dev.azure.com/org/project/_wiki/wikis/docs/42/Setup-Guide
Bot: [fetching content...]
Bot: Got it! Learned from URL: Wiki: Setup Guide
     ID: abc-123 | Scope: global

User: @KnowledgeBot learn from https://contoso.sharepoint.com/sites/team/Shared%20Documents/spec.pdf
Bot: [fetching content...]
Bot: Got it! Learned from URL: spec.pdf
     ID: def-456 | Scope: global

User: @KnowledgeBot learn from https://example.com/blog/best-practices
Bot: [fetching content...]
Bot: Got it! Learned from URL: best-practices
     ID: ghi-789 | Scope: global
```

The bot auto-detects the URL type and uses the appropriate API (DevOps client for wiki/repo files, parser for documents, HTML extraction for web pages). Source citations link back to the original URL.

## Action Points

Extract action items from threads or inline text:

```
User (in thread): @KnowledgeBot action points
Bot: Action Points (3 items)
     1. Deploy hotfix to GW-04 fleet — @alice (by Friday)
     2. Update runbook with rollback steps — @bob
     3. Schedule follow-up with Acme — unassigned (by next week)

     Meeting notes also saved as learning (abc-789)
```

Or paste meeting notes inline:
```
User: @KnowledgeBot action points We discussed deploying the fix on Friday, Alice will handle it...
```

Identifies assignees from @mentions and deadlines. Notes are also saved as a learning.

## Reminders

```
User: @KnowledgeBot remind me in 2 hours about the Acme meeting
Bot: Got it! I'll remind you in 2 hours about "the Acme meeting".

[2 hours later, via DM]
Bot: Reminder: the Acme meeting
     (link to original message)
```

Supported time formats: `in 30 minutes`, `in 2 hours`, `in 3 days`, `tomorrow`, `next week`.

## Passive Channel Listening

Enable the bot to silently learn every message in a channel:
```
User: @KnowledgeBot listen here
Bot: Now passively listening to this channel. All messages will be saved as learnings.
     Use `stop listening` to disable.
```

Messages are ingested silently (no confirmation per message). The bot skips its own messages and @mention commands. Useful for channels like #incidents, #field-reports, or #customer-feedback.

```
User: @KnowledgeBot stop listening
Bot: Stopped listening to this channel. Messages will no longer be passively ingested.
```

Listening state persists across bot restarts.

## CRUD Operations

```
@KnowledgeBot list my learnings
@KnowledgeBot list learnings about "Acme"
@KnowledgeBot update learning <id> "corrected text"
@KnowledgeBot delete learning <id>
```

## Stats

```
User: @KnowledgeBot stats
Bot: Knowledge Base Stats
     Total learnings: 142
     Added this week: 23
     Your learnings: 18
```

## Synced Document Sources

```
User: @KnowledgeBot sources
Bot: Synced Document Sources

     - SharePoint: 42 documents
     - azure_devops: 18 documents

     Recently synced:
     - 2026-03-07 14:32  Network Architecture Guide (link) (SharePoint)
     - 2026-03-07 14:30  Find new rock-pi over network (link) (azure_devops)
     ...
```

## Export

```
User: @KnowledgeBot export
Bot: [JSON dump of all learnings]
```

## Private Learnings (DM)

DM the bot directly for private learnings:
```
User (DM): Budget for Project X is $500k
Bot: Got it! Learned: Budget for Project X... | Scope: private
```

Private learnings are only queryable by you.

## PR Status

Check open pull requests across all or specific projects:

```
User: @KnowledgeBot open prs
Bot: [checking open pull requests...]
Bot: Open PRs — Oxiom (2)

  !142 Fix sensor timeout
  feature/sensor → main by Alice · 3 days old
  Reviewers: Bob, Carol

  !138 Add retry logic to MQTT
  fix/mqtt-retry → main by Bob · 5 days old
  Reviewers: Alice

  Open PRs — Tracker (1)

  !135 Update API docs
  docs/api → main by Carol · 7 days old
```

Filter by project:
```
User: @KnowledgeBot pr status Oxiom
Bot: [checking open pull requests...]
Bot: Open PRs — Oxiom (2)
     ...
```

Also triggered by: `pr nudge`, `pending prs`, `prs to review`. Draft PRs are excluded. All PR titles include clickable links to Azure DevOps.

## Goal / Epic Progress

Track sprint progress against Azure DevOps Epics:

```
User: @KnowledgeBot goal progress
Bot: [checking goal progress...]
Bot: Goal Progress (3 Epics)

  Overall sprint health: Two of three goals are on track...

  :large_blue_circle: Ship v2.1 Release (#89)
  Progress: 8/12 items (67%) — 3 In Progress, 1 New
  PRs merged: 3
    - !142 Fix sensor timeout (Alice)
    - !145 Update billing API (Bob)
    - !148 Add retry logic (Carol)
  Remaining:
    - #234 Billing UI migration (In Progress, Alice)
    - #238 Integration tests (New, unassigned)

  :large_green_circle: Improve Gateway Reliability (#92)
  Progress: 5/8 items (63%) — 2 In Progress, 1 New
  PRs merged: 1
    - !150 Gateway reconnect handler (Dave)
  Remaining:
    - #245 Load testing (In Progress, Eve)
    - #248 Monitoring alerts (New, unassigned)
```

Filter by project:
```
User: @KnowledgeBot goal progress Oxiom
Bot: [checking goal progress for Oxiom...]
Bot: Goal Progress (2 Epics)
     ...
```

Also triggered by: `epic status`, `sprint progress`, `sprint status`, `how are we tracking on goals?`.

**How it works:**
1. Discovers current iterations across all teams in the project (supports multiple sprint boards)
2. Fetches all work items in those iterations (including done/closed)
3. Walks up parent chains to find ancestor Epics (up to 5 levels)
4. Groups sprint items under their Epic and counts completion
5. Finds recently merged PRs linked to sprint work items
5. Generates an LLM summary of overall sprint health
6. Goal progress is also included in weekly digests

## Weekly Progress Briefing

Posted automatically (configurable day/time) or triggered manually with `@bot digest`:
```
Bot (in #knowledge): Weekly Progress (12 learnings, 8 merged PRs)

  ## Oxiom (globalConnectivity)
  - 5 PRs merged: sensor timeout fix, API pagination, login refactor...
  - Key learnings: Acme switched to quarterly billing, MQTT reconnect strategy documented

  ## Tracker (assetTracker)
  - 3 PRs merged: battery alert threshold, GPS accuracy improvement...

  ## Team Knowledge Highlights
  - Customer insights: Northwind prefers PDF invoices
  - New entities discovered: Northwind, OTA v2.1, MQTT broker
```

The briefing combines merged PRs from all Azure DevOps projects with new learnings and entity discoveries. Projects are displayed using their friendly alias names when configured.

### Per-project digests

Send a separate briefing per project to different Slack channels:
```dotenv
DIGEST_PROJECT_CHANNELS=Oxiom:C0123ABC,Cloo:C0456DEF
```

Each project gets its own briefing containing only its PRs, posted to its designated channel. Runs on the same schedule as the global digest (5 minutes after).

### Manual trigger
```
User: @KnowledgeBot digest
Bot: [generating weekly briefing...]
Bot: Weekly Progress (12 learnings, 8 merged PRs)
     ...

User: @KnowledgeBot digest Oxiom
Bot: [generating weekly briefing for Oxiom...]
Bot: Weekly Progress (12 learnings, 5 merged PRs)
     ...
```

Also triggered by: `weekly briefing`, `weekly summary`, `briefing`.

## PR Review Nudges

When `DIGEST_PROJECT_CHANNELS` is set, the bot posts a daily reminder of open PRs to each project's channel on weekdays:

```
Bot (in #oxiom, 10:30 AM): Open PRs — Oxiom (3)

  !142 Fix sensor timeout
  feature/sensor → main by Alice · 3 days old
  Reviewers: Bob, Carol

  !138 Add retry logic to MQTT
  fix/mqtt-retry → main by Bob · 5 days old
  Reviewers: Alice

  !135 Update API docs
  docs/api → main by Carol · 7 days old
  Reviewers: (none)
```

Each PR shows title with link, branch, author, age, and reviewers. Draft PRs are excluded, and only PRs older than 48 hours are shown (configurable via `PR_NUDGE_MIN_AGE_HOURS`). Channels with no matching PRs are silently skipped.

Configure the schedule via `PR_NUDGE_DAY` (default: `mon-fri`), `PR_NUDGE_HOUR` and `PR_NUDGE_MINUTE` (defaults: 10:30 UTC). `PR_NUDGE_DAY` accepts APScheduler `day_of_week` syntax: `mon-fri`, `mon,wed,fri`, `0-4`, etc.

## Querying External Databases

Ask natural language questions against live external databases (CRM, IoT, etc.):

```
User: @KnowledgeBot How many active customers do we have?
Bot: [querying CRM System]
Bot: You currently have 142 active customer accounts, with 23 added this quarter.
     Source: CRM System | 142 rows queried
```

The bot auto-detects which database to query based on keywords. If the query returns **0 rows**, the bot automatically falls through to the knowledge base instead.

You can also target a specific database explicitly:

```
User: @KnowledgeBot query iot: what devices have low battery?
Bot: [querying IoT Platform]
Bot: 5 devices currently have battery below 20%:
     - Tracker T-042 (12%, last seen 2 hours ago)
     - Tracker T-089 (8%, last seen 30 minutes ago)
     ...
     Source: IoT Platform | 5 rows queried
```

**How it works:**
1. Keywords in your question are matched to configured databases
2. The bot auto-discovers the database schema
3. Claude generates a safe, read-only SQL query
4. If 0 rows returned, falls back to knowledge base search
5. Results are combined with team knowledge for a natural answer

**Safety:** Only SELECT queries are allowed. Sensitive columns (passwords, tokens, SSN, etc.) are blocked at both schema and query levels. Queries have timeouts and row limits.

**Setup:** See the `external_databases.example.json` file and set `EXT_DB_<NAME>_URL` env vars. The feature is silently disabled when no config is present.

## Azure DevOps

Ask about work items, PRs, and pipelines — across all configured projects. Responses include clickable links to Azure DevOps:
```
User: @KnowledgeBot What are the open PRs?
Bot: There are 3 open pull requests across Oxiom and Tracker:
     1. !142 Fix sensor timeout (by Alice, reviewers: Bob) [link]
     ...
```

### Filter by person or project

Queries support filtering by person name and/or project (using real names or aliases):
```
User: @KnowledgeBot Which PRs does Johan have in Oxiom?
Bot: Johan has 2 open pull requests in Oxiom:
     ...

User: @KnowledgeBot Which remaining tasks does Alice have in Oxiom?
Bot: Alice has 3 active tasks in Oxiom (globalConnectivity):
     ...

User: @KnowledgeBot What tasks are assigned to Alice?
Bot: Alice has 5 open work items across all projects:
     ...
```

Supported person phrasings: `does X have`, `assigned to X`, `X's tasks`, `by X`, `for X`.

### Create work items

Create tasks, bugs, and other work items directly from Slack:
```
User: @KnowledgeBot create task: Fix sensor timeout in GW-04
Bot: :rocket: Creating Task in Oxiom (globalConnectivity)...
Bot: Task #523 created in Oxiom (globalConnectivity)
     Title: Fix sensor timeout in GW-04
     Open in Azure DevOps (link)

User: @KnowledgeBot create bug in Tracker: Login crashes on Safari
Bot: :rocket: Creating Bug in Tracker (assetTracker)...
Bot: Bug #524 created in Tracker (assetTracker)
     ...
```

Supported types: `task`, `bug`, `issue`, `user story`, `feature`.
Use `in <project>` to target a specific project (alias or real name). Defaults to the first configured project.
Add a description on the next line after the title.

### Project aliases

Map friendly product names to internal Azure DevOps project names:
```
AZURE_DEVOPS_PROJECT_ALIASES=Oxiom:globalConnectivity,Tracker:assetTracker
```

Users can then say "Oxiom" instead of "globalConnectivity" in any query or command. Case-insensitive. Real project names are resolved from the API at boot, so any casing in the env var works.

### Wiki sync

Wiki pages (when sync is enabled) are searchable through regular knowledge base queries — no special syntax needed. Source citations show DevOps Wiki badges with links.

### Git repo documentation sync

Sync documentation files (Markdown, text, etc.) from specific Azure DevOps Git repositories into the knowledge graph:

```dotenv
# Comma-separated list of "project/repoName" to sync
AZURE_DEVOPS_SYNC_REPOS=globalConnectivity/docs,assetTracker/hardware-docs

# Optional: file patterns to sync (default: *.md,*.txt,*.rst)
AZURE_DEVOPS_REPO_FILE_PATTERNS=*.md,*.txt,*.rst

# Optional: sync interval in hours (default: 6)
AZURE_DEVOPS_REPO_SYNC_INTERVAL_HOURS=6
```

Only the specified repositories are synced — the bot does not crawl all repos. Files are synced with content hash change detection (same as wiki sync), so unchanged files are skipped on subsequent runs. Synced documentation is searchable through regular knowledge base queries. Source citations link back to the file in Azure DevOps.

Project aliases work in `AZURE_DEVOPS_SYNC_REPOS` — e.g. `Oxiom/docs` resolves to `globalConnectivity/docs`.

## Web Monitoring

Monitor competitors, industry news, and web pages for changes. The bot auto-detects URL type (RSS feed vs web page) and discovers RSS feeds from HTML pages.

### Adding monitors

```
User: @KnowledgeBot monitor add https://example.com/news/
Bot: :mag: Checking https://example.com/news/ ...
Bot: :satellite_antenna: Monitor added: `example-com-news`
     Type: web_page (auto-detected) | Interval: every 3h
     URL: https://example.com/news/

     :link: Also discovered and added 1 RSS feed(s):
       • `example-com-feed` (https://example.com/feed/)
     First check will run shortly.

User: @KnowledgeBot monitor add search energy sector AI every 6h
Bot: :satellite_antenna: Monitor added: `search-energy-sector-ai`
     Type: search (Google News) | Interval: every 6h
     Query: energy sector AI
     First check will run shortly.
```

### Listing and managing monitors

```
User: @KnowledgeBot monitor list
Bot: Web Monitors (3)
     example-com-news  | web_page | every 3h | active
     example-com-feed  | rss      | every 3h | active
     search-energy-ai  | search   | every 6h | paused

User: @KnowledgeBot monitor pause example-com-news
Bot: :pause_button: Monitor `example-com-news` paused.

User: @KnowledgeBot monitor resume example-com-news
Bot: :arrow_forward: Monitor `example-com-news` resumed.

User: @KnowledgeBot monitor remove example-com-news
Bot: :wastebasket: Monitor `example-com-news` removed.
```

### Checking monitors manually

Run an immediate check and see per-item scoring details:

```
User: @KnowledgeBot monitor check example-com-feed
Bot: :hourglass_flowing_sand: Checking `example-com-feed`...
Bot: :white_check_mark: `example-com-feed` — fetched 12, new 3, processed 3
     :mega: `0.85` industry_news | *Acme announces IoT partnership*
          _Acme Corp partners with SensorCo for industrial IoT solutions_
     :brain: `0.42` hiring | *Acme opens 5 engineering positions*
          _Competitor expanding engineering team in Stockholm_
     :fast_forward: `0.15` other | *Cookie policy update*

     _:mega: posted (≥0.6) · :brain: ingested (≥0.3) · :fast_forward: skipped (<0.3)_
```

### Setting the news channel

```
User: @KnowledgeBot monitor channel #competitive-intel
Bot: :mega: Monitor news channel set to #competitive-intel.
```

The Slack command takes precedence over the `MONITOR_NEWS_CHANNEL` env var.

### How it works

1. **Fetch** — Each monitor source (RSS, Google News RSS, web page) fetches items periodically
2. **Deduplicate** — Items are checked against `monitor_items` table by external ID and content hash
3. **Score** — LLM (Gemini Flash) evaluates relevance with keywords, returns score (0–1), category, and summary
4. **Ingest** — Items scoring ≥0.3 are ingested as learnings (searchable via regular knowledge base queries)
5. **Post** — Items scoring ≥0.6 and marked as interesting are posted to the news channel with category emoji
6. **Record** — All processed items are recorded to prevent reprocessing

Items posted to the news channel include category emoji, title with link, summary, source feed, and date. Ingested items are searchable through regular bot questions with `:satellite_antenna:` source badges.

## Scheduled Tasks

Automate recurring checks against databases, URLs, or the knowledge base. The bot gathers data, analyzes it with an LLM, and posts alerts to Slack only when something noteworthy is found.

### Adding tasks

Three task types are available: `db` (query external databases), `web` (fetch URL content), and `kb` (search the knowledge base).

```
User: @KnowledgeBot task add db every 6h: check if IoT device count is stable compared to 24h ago -> #iot-monitoring
Bot: :clock1: Task added: `db-check-if-iot-device`
     Type: db | Schedule: every 6h
     Instruction: check if IoT device count is stable compared to 24h ago
     Channel: #iot-monitoring
     First run will start shortly.

User: @KnowledgeBot task add db fleet_db daily 09:00: summarize yesterday's error rates by category -> #ops-daily
Bot: :clock1: Task added: `db-summarize-yesterdays-error-rates`
     Type: db | Schedule: daily at 09:00
     Instruction: summarize yesterday's error rates by category
     Database: fleet_db
     Channel: #ops-daily
     First run will start shortly.

User: @KnowledgeBot task add web https://meteo.site/latest every 1h: alert if temperature is above 35C or below -10C -> #weather
Bot: :clock1: Task added: `web-alert-if-temperature-is`
     Type: web | Schedule: every 1h
     Instruction: alert if temperature is above 35C or below -10C
     URL: https://meteo.site/latest
     Channel: #weather
     First run will start shortly.

User: @KnowledgeBot task add kb weekdays 08:00: any new security-related learnings since yesterday? -> #security
Bot: :clock1: Task added: `kb-any-new-security-related`
     Type: kb | Schedule: weekdays at 08:00
     Instruction: any new security-related learnings since yesterday?
     Channel: #security
     First run will start shortly.
```

**Schedule formats:**
- `every 5m` / `every 6h` / `every 2d` — interval triggers
- `daily` / `daily 09:00` / `daily at 14:30` — cron, defaults to 09:00
- `weekdays` / `weekdays 14:00` / `weekdays at 08:00` — cron, mon-fri, defaults to 09:00
- `cron 0 */6 * * *` — raw cron expression (minute hour day month day_of_week)

**Channel targeting:** Append `-> #channel` to any `task add` command to post alerts to a specific channel. If omitted, alerts go to the channel where the command was issued.

### Listing tasks

```
User: @KnowledgeBot task list
Bot: Scheduled Tasks (3)

     db-check-if-iot-device — db :large_green_circle: Active
     Schedule: every 6h
     Instruction: check if IoT device count is stable compared to 24h ago
     Channel: #iot-monitoring

     web-alert-if-temperature-is — web :large_green_circle: Active
     Schedule: every 1h
     Instruction: alert if temperature is above 35C or below -10C
     URL: https://meteo.site/latest
     Channel: #weather

     kb-any-new-security-related — kb :pause_button: Paused
     Schedule: weekdays at 08:00
     Instruction: any new security-related learnings since yesterday?
     Channel: #security
```

### Running a task immediately

Use `task check` to trigger a task right now and see the results inline (always reports, even if nothing noteworthy):

```
User: @KnowledgeBot task check db-check-if-iot-device
Bot: :hourglass_flowing_sand: Running `db-check-if-iot-device`...
Bot: :bell: Task `db-check-if-iot-device` — Device count dropped 15% in the last 24h (from 1,204 to 1,023)
     Alert posted to #iot-monitoring
```

If the task finds nothing noteworthy:
```
User: @KnowledgeBot task check db-check-if-iot-device
Bot: :hourglass_flowing_sand: Running `db-check-if-iot-device`...
Bot: :white_check_mark: Task `db-check-if-iot-device` — Device count is stable at 1,204 (±0.3% over 24h)
```

### What alerts look like

When a scheduled task detects something noteworthy, it posts to the configured channel:

```
Bot (in #iot-monitoring):
     :warning: Scheduled Task: db-check-if-iot-device
     Device count dropped 15% in the last 24h (from 1,204 to 1,023).
     181 devices went offline, concentrated in the EU-West region.

     Type: db | Schedule: every 6h
```

Severity levels determine the emoji: `:information_source:` (info), `:warning:` (warning), `:rotating_light:` (critical).

### Viewing run history

```
User: @KnowledgeBot task history db-check-if-iot-device
Bot: :clock1: Task `db-check-if-iot-device` — Last 5 run(s):
     :white_check_mark: 2026-03-12 18:00 — success :bell: — Device count dropped 15%
     :white_check_mark: 2026-03-12 12:00 — success — Device count stable
     :white_check_mark: 2026-03-12 06:00 — success — Device count stable
     :x: 2026-03-12 00:00 — error — Query timed out (10s)
     :white_check_mark: 2026-03-11 18:00 — success — Device count stable
```

### Pausing and resuming

```
User: @KnowledgeBot task pause db-check-if-iot-device
Bot: :pause_button: Task `db-check-if-iot-device` paused.

User: @KnowledgeBot task resume db-check-if-iot-device
Bot: :arrow_forward: Task `db-check-if-iot-device` resumed.
```

### Updating tasks

Change schedule, channel, or instruction without recreating the task:

```
User: @KnowledgeBot task update db-check-if-iot-device schedule every 3h
Bot: :gear: Task `db-check-if-iot-device` schedule updated to: every 3h

User: @KnowledgeBot task update db-check-if-iot-device channel #ops-critical
Bot: :gear: Task `db-check-if-iot-device` channel updated to #ops-critical

User: @KnowledgeBot task update db-check-if-iot-device instruction: check if IoT device count dropped more than 5% in the last 12h
Bot: :gear: Task `db-check-if-iot-device` instruction updated: check if IoT device count dropped more than 5% in the last 12h
```

### Removing tasks

```
User: @KnowledgeBot task remove db-check-if-iot-device
Bot: :wastebasket: Task `db-check-if-iot-device` removed.
```

### How it works

1. **Gather** — Data is collected based on task type:
   - `db`: Routes to the appropriate external database (explicit or auto-detected), generates SQL, executes query, formats results
   - `web`: Fetches the URL via HTTP, strips HTML tags, truncates to ~8000 characters
   - `kb`: Searches the Graphiti knowledge graph, formats matching facts
2. **Analyze** — LLM (Gemini Flash) evaluates the data against the user's instruction and returns:
   - `should_alert` (boolean) — whether the team should be notified
   - `summary` — one-line description of the finding
   - `severity` — info, warning, or critical
   - `details` — optional additional context
3. **Post** — If `should_alert` is true (or `task check` was used), posts a formatted alert to the target channel
4. **Record** — Saves the run result to `task_runs` table (status, summary, tokens used). Runs older than 30 days are auto-cleaned.

**Key design choice:** The LLM defaults to `should_alert: false` unless there's a clear, noteworthy signal. This prevents alert fatigue from routine/expected results.

## LLM Token Usage (Web Dashboard)

View token consumption broken down by time period, operation, and model at `/analytics` on the web dashboard:

```
LLM Token Usage

  Today: 12,450 tokens (23 calls)
  This Week: 89,200 tokens (156 calls)
  This Month: 342,800 tokens (612 calls)

Token Usage by Operation (30 days)
  Operation          Calls   Input    Output   Total
  query_synthesis    89      45,200   22,100   67,300
  monitor_score      312     62,400   15,600   78,000
  intent             156     3,120    780      3,900
  digest             4       8,400    6,000    14,400
  ...

Token Usage by Model (30 days)
  Model                  Calls   Input    Output   Total
  gemini-2.5-flash       468     65,520   16,380   81,900
  claude-sonnet-4-6      89      45,200   22,100   67,300
  claude-haiku-4-5       12      2,400    1,200    3,600
```

Token tracking is automatic — every LLM call is tagged with an operation label, including Graphiti's internal calls (entity extraction, dedup, edge creation) which are tracked as `graphiti:slack`, `graphiti:sharepoint`, etc. The bot also logs warnings for expensive operations:
- Individual calls exceeding 5,000 total tokens
- Ingestions that split into >3 chunks (each triggers Graphiti extraction)
- Monitor check cycles with >10 new items to score

Per-article token costs appear in the bot logs during monitor checks:
```
Monitor acme-news | Acme announces IoT deal | score=0.85 ... | tokens: score=380, graphiti_est~2000, total~2380
```

## Greetings & Thanks

The bot responds naturally to casual messages without hitting the LLM:
```
User: @KnowledgeBot hey!
Bot: Hey! I'm KnowledgeBot — your team's knowledge bot. Tell me something to remember, or ask me a question!

User: @KnowledgeBot thanks
Bot: You're welcome!
```
