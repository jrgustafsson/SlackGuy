# Getting Started

This guide walks you through obtaining every required token/key and launching KnowledgeBase. The only things you need on your machine are **Docker**, **Docker Compose**, and a **web browser** - all databases and services run inside the compose stack.

---

## Prerequisites

| Requirement | Why |
|---|---|
| Docker & Docker Compose | Runs Neo4j, PostgreSQL, and the bot (plus optional web dashboard) |
| A Slack workspace where you can create apps | The bot lives in Slack |
| An Anthropic account | Powers user-facing answer synthesis and SQL generation |
| A Google AI account *(optional but recommended)* | Google Gemini for cheap intent classification and entity extraction |
| A Voyage AI account | Generates embeddings for semantic search |

---

## Step 1 - Create the Slack App

### 1.1 Start a new app

1. Open https://api.slack.com/apps and sign in to your workspace.
2. Click **Create New App** > **From scratch**.
3. Name the app `KnowledgeBot` (or anything you like) and pick the workspace you want to install it in.
4. Click **Create App**. You land on the **Basic Information** page.

### 1.2 Enable Socket Mode (gives you `SLACK_APP_TOKEN`)

Socket Mode lets the bot connect over a WebSocket - no public URL or ngrok required.

1. In the left sidebar click **Socket Mode**.
2. Toggle **Enable Socket Mode** to on.
3. You are prompted to create an **App-Level Token**.
   - Name it something like `knowledgebase-socket`.
   - Add the scope **`connections:write`**.
   - Click **Generate**.
4. Copy the token that appears. It starts with **`xapp-`**.

> Save this as `SLACK_APP_TOKEN` in your `.env` file later.

### 1.3 Add bot token scopes (permissions)

1. In the left sidebar click **OAuth & Permissions**.
2. Scroll to **Scopes** > **Bot Token Scopes** and add all of the following:

| Scope | Purpose |
|---|---|
| `app_mentions:read` | Receive @KnowledgeBot messages in channels |
| `chat:write` | Send replies and digests |
| `im:history` | Read DM messages sent to the bot |
| `im:read` | See the list of DM conversations |
| `im:write` | Open / send DMs |
| `channels:history` | Read channel messages (for thread context and passive listening) |
| `groups:history` | *(optional)* Same as above but for private channels |
| `reactions:read` | Read reactions for thumbs-up/down feedback |

### 1.4 Subscribe to events

1. In the left sidebar click **Event Subscriptions**.
2. Toggle **Enable Events** to on.
3. Under **Subscribe to bot events** add:

| Event | Purpose |
|---|---|
| `app_mention` | Bot is @mentioned in a channel |
| `message.im` | Bot receives a direct message |
| `message.channels` | Passive channel listening (auto-learn from channel messages) |
| `message.groups` | *(optional)* Same as above but for private channels |

4. Click **Save Changes**.

> **Note:** `message.channels` is required for the `listen here` / `stop listening` feature. Without it the bot can only respond to @mentions and DMs.

### 1.5 Allow DMs

1. In the left sidebar click **App Home**.
2. Under **Show Tabs**, make sure **Messages Tab** is enabled and **Allow users to send Slash commands and messages from the messages tab** is checked.

### 1.6 Install to workspace (gives you `SLACK_BOT_TOKEN`)

1. In the left sidebar click **Install App** (or go back to **OAuth & Permissions**).
2. Click **Install to Workspace** and approve the permissions.
3. Copy the **Bot User OAuth Token**. It starts with **`xoxb-`**.

> Save this as `SLACK_BOT_TOKEN` in your `.env` file later.

---

## Step 2 - Get an Anthropic API key

1. Go to https://console.anthropic.com/ and sign in (or create an account).
2. In the left sidebar click **API Keys** (or go directly to https://console.anthropic.com/settings/keys).
3. Click **Create Key**, give it a name like `knowledgebase`, and copy the key. It starts with **`sk-ant-`**.

> Save this as `ANTHROPIC_API_KEY` in your `.env` file later.

### Billing note

KnowledgeBase uses a tiered model strategy across two providers to minimize cost:
- **Google Gemini 2.5 Flash** for intent classification and knowledge graph extraction (cheapest, high volume)
- **Claude Haiku 4.5** for SQL generation (~$0.80/M input tokens)
- **Claude Sonnet 4.6** for user-facing answer synthesis and progress briefings (~$3/M input tokens)
- **Prompt caching** is enabled automatically for Anthropic — repeated system prompts cost 90% less on cache hits
- **Automatic fallback** — if Anthropic usage limits are hit, calls fall back to Gemini automatically

All model choices are configurable via env vars (`INTENT_MODEL`, `EXTRACTION_MODEL`, `SYNTHESIS_MODEL`, `SQL_MODEL`). Any model prefixed with `gemini-` routes to Google, everything else to Anthropic. Expected cost for a 10-30 person team: roughly **$5-15/month**.

Make sure you have billing enabled or sufficient credits in your Anthropic account. A Google API key (`GOOGLE_API_KEY`) is optional but strongly recommended for cost savings.

---

## Step 3 - Get a Voyage AI API key

Voyage AI provides the embeddings that power semantic search.

1. Go to https://dash.voyageai.com/ and sign in (or create an account).
2. Navigate to **API Keys** (https://dash.voyageai.com/api-keys).
3. Click **Create new API key**, give it a name, and copy the key. It starts with **`pa-`**.

> Save this as `VOYAGE_API_KEY` in your `.env` file later.

### Billing note

KnowledgeBase uses the `voyage-3` model. Voyage AI offers a free tier. For a medium team expect well under $5/month.

---

## Step 4 - Get a Google Gemini API key (optional but recommended)

Google Gemini handles the high-volume, low-cost tasks (intent classification, entity extraction). Without it, those tasks fall back to Anthropic Claude (which works but costs more).

1. Go to https://aistudio.google.com/app/apikey and sign in with a Google account.
2. Click **Create API key** and copy it.

> Save this as `GOOGLE_API_KEY` in your `.env` file later.

### Billing note

Gemini 2.5 Flash is extremely affordable. For a medium team expect well under $2/month for extraction + intent.

---

## Step 5 - Configure the `.env` file

Now bring it all together. From the project root:

```bash
cp .env.example .env
```

Open `.env` in your editor and paste in the keys you collected:

```dotenv
# REQUIRED - paste your actual values
SLACK_BOT_TOKEN=xoxb-1234567890-...
SLACK_APP_TOKEN=xapp-1-A0123456789-...
ANTHROPIC_API_KEY=sk-ant-api03-...
VOYAGE_API_KEY=pa-...

# RECOMMENDED - enables cheap Gemini models for extraction/intent
GOOGLE_API_KEY=your-google-api-key

# OPTIONAL - internal database passwords (defaults work fine)
NEO4J_PASSWORD=changeme
DB_PASSWORD=changeme
```

That is all you need to edit. Everything else is self-contained:

| What | Where it lives | How it's wired |
|---|---|---|
| Neo4j (knowledge graph) | `neo4j` container, ports 7474/7687 | docker-compose hardcodes `bolt://neo4j:7687` for the bot and web containers |
| PostgreSQL (app data) | `postgres` container, port 5432 | docker-compose hardcodes `postgresql+asyncpg://kb:<DB_PASSWORD>@postgres:5432/knowledgebase` |
| Bot | `bot` container | Connects to Slack via Socket Mode (outbound WebSocket, no inbound ports) |
| Web dashboard *(optional)* | `web` container, port 8000 | Only starts with `--profile web` |

You do **not** need to set `NEO4J_URI`, `DATABASE_URL`, or any host/port variables — docker-compose handles all internal networking automatically.

---

## Step 6 - Start everything

```bash
docker compose up -d
```

Docker Compose will:
1. Pull the `neo4j:5-community` and `postgres:16` images.
2. Build the KnowledgeBase application image.
3. Start Neo4j and PostgreSQL, waiting for their health checks to pass.
4. Start the `bot` (connects to Slack via Socket Mode).

The web dashboard is **not started by default**. To include it:

```bash
docker compose --profile web up -d
```

If you use a custom env file:

```bash
docker compose --env-file .env.myteam --profile web up -d
```

### Watch the logs

```bash
# All services
docker compose logs -f

# Just the bot
docker compose logs -f bot
```

You should see:
```
bot-1  | INFO __main__: Starting KnowledgeBase bot...
bot-1  | INFO __main__: LLM models — intent: gemini-2.5-flash, extraction: gemini-2.5-flash, synthesis: claude-sonnet-4-6, sql: claude-haiku-4-5-20251001
bot-1  | INFO __main__: Embedding model: voyage-3
bot-1  | INFO __main__: Initializing database...
bot-1  | INFO __main__: Initializing Graphiti knowledge graph...
bot-1  | INFO src.graph.client: Graphiti initialized and connected to Neo4j.
bot-1  | INFO __main__: Scheduler started.
bot-1  | INFO __main__: Slack bot is running (Socket Mode). Press Ctrl+C to stop.
```

---

## Step 7 - Verify it works

### 6.1 Check the web dashboard (if enabled)

If you started with `--profile web`, open http://localhost:8000 in your browser. You should see the KnowledgeBase dashboard with 0 learnings and 0 entities.

### 6.2 Check Neo4j browser (optional)

Open http://localhost:7474. Log in with username `neo4j` and the `NEO4J_PASSWORD` from your `.env` (default: `changeme`).

### 6.3 Test the bot in Slack

Go to any channel where you've added the bot (or DM it directly) and try:

```
@KnowledgeBot help
```

You should get a help message listing all commands.

Then add a learning:

```
@KnowledgeBot Customer Acme prefers quarterly billing and always needs PDF invoices
```

And ask a question:

```
@KnowledgeBot What do we know about Acme?
```

---

## Step 8 - Optional configuration

### Enable the weekly digest

Set `DIGEST_CHANNEL_ID` in your `.env` to a Slack channel ID where the bot should post a weekly progress briefing (merged PRs + new learnings).

**Finding a channel ID:** Open Slack → right-click a channel name → **View channel details** → scroll to the bottom of the panel — the ID starts with `C` (e.g. `C0123456789`).

```dotenv
DIGEST_CHANNEL_ID=C0123456789
DIGEST_CRON_DAY=mon
DIGEST_CRON_HOUR=9
```

#### Per-project digests

You can also send a separate briefing per project to different channels. Each briefing only includes PRs for that project:

```dotenv
DIGEST_PROJECT_CHANNELS=Oxiom:C0123ABC,Cloo:C0456DEF
```

Uses project aliases or real DevOps names. Per-project digests run 5 minutes after the global one. Both are optional and independent — you can use either or both.

You can also trigger a digest manually at any time: `@bot digest` (all projects) or `@bot digest Oxiom` (single project).

#### PR review nudges

When `DIGEST_PROJECT_CHANNELS` is configured, the bot also posts open PR reminders to each project's channel. Configure the schedule:

```dotenv
PR_NUDGE_DAY=mon-fri                 # APScheduler day_of_week format (default: mon-fri)
PR_NUDGE_HOUR=10
PR_NUDGE_MINUTE=30
```

`PR_NUDGE_DAY` accepts APScheduler `day_of_week` syntax: `mon-fri`, `mon,wed,fri`, `0-4`, `0,2,4`, etc. Defaults to 10:30 UTC on weekdays. Channels with no open PRs are silently skipped.

Restart the bot after changing `.env`:

```bash
docker compose restart bot
```

### Connect external databases (optional)

If your team has external PostgreSQL databases (CRM, IoT platform, etc.), you can let the bot query them with natural language.

1. Copy the example config:
```bash
cp external_databases.example.json external_databases.json
```

2. Edit `external_databases.json` to match your databases. Each database entry needs:
   - A `name` and `display_name`
   - `routing_keywords` — words that trigger this database (e.g. "customer", "fleet")
   - `env_prefix` — used to find the connection URL env var

3. Set connection URLs in `.env` (use **read-only** database users):
```dotenv
EXT_DB_CRM_URL=postgresql+asyncpg://readonly:password@crm-host:5432/crm
EXT_DB_IOT_URL=postgresql+asyncpg://readonly:password@iot-host:5432/iot
```

4. Restart the bot:
```bash
docker compose restart bot
```

The bot will auto-discover table schemas and route questions based on keywords. If the config file is missing, the feature is silently disabled.

> **Security:** Always use read-only PostgreSQL users. The bot also validates all generated SQL (blocks writes, sensitive columns like passwords/tokens, system catalogs) and enforces query timeouts and row limits.

### Connect SharePoint (or other document sources)

KnowledgeBase can periodically sync documents from SharePoint into the knowledge graph, so team members can ask questions about information that lives outside Slack.

#### 1. Register an Azure AD (Entra ID) application

1. Go to the [Azure Portal](https://portal.azure.com/) and sign in with a work/school account that has admin access to your Azure AD tenant.
2. Navigate to **Microsoft Entra ID** > **App registrations** > **New registration**.
3. Fill in:
   - **Name**: `KnowledgeBase SharePoint Reader` (or any name you like)
   - **Supported account types**: "Accounts in this organizational directory only"
   - **Redirect URI**: leave blank (not needed for app-only auth)
4. Click **Register**. You land on the app's **Overview** page.
5. Copy the **Application (client) ID** and **Directory (tenant) ID** — you'll need both.

#### 2. Create a client secret

1. In the app registration, go to **Certificates & secrets** > **Client secrets** > **New client secret**.
2. Give it a description (e.g. `knowledgebase`) and pick an expiry (e.g. 24 months).
3. Click **Add** and immediately copy the **Value** (you won't see it again).

#### 3. Grant SharePoint read permissions

1. In the app registration, go to **API permissions** > **Add a permission**.
2. Choose **Microsoft Graph** > **Application permissions**.
3. Search for and add **`Sites.Read.All`** (reads files from all SharePoint sites).
4. Click **Add permissions**.
5. Click **Grant admin consent for [your org]** (requires Global Admin or Privileged Role Administrator).

After granting consent, the **Status** column should show a green checkmark for `Sites.Read.All`.

#### 4. Find your SharePoint Site ID

You need the site ID for each SharePoint site you want to index.

**Option A: Graph Explorer (easiest — no tools needed)**

1. Open the [Graph Explorer](https://developer.microsoft.com/en-us/graph/graph-explorer) and sign in with your work account.
2. In the query bar, enter:
   ```
   GET https://graph.microsoft.com/v1.0/sites/{your-tenant}.sharepoint.com:/sites/{site-name}
   ```
   For example: `https://graph.microsoft.com/v1.0/sites/contoso.sharepoint.com:/sites/Engineering`
3. Click **Run query**.
4. In the response JSON, copy the `"id"` field.

The site ID looks like: `contoso.sharepoint.com,xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx,yyyyyyyy-yyyy-yyyy-yyyy-yyyyyyyyyyyy`

**Option B: Use your app's own credentials (CLI)**

Since you already registered the Azure AD app, you can get a token with it directly:

```bash
# 1. Get an access token using your app credentials
TOKEN=$(curl -s -X POST \
  "https://login.microsoftonline.com/{tenant-id}/oauth2/v2.0/token" \
  -d "client_id={client-id}" \
  -d "client_secret={client-secret}" \
  -d "scope=https://graph.microsoft.com/.default" \
  -d "grant_type=client_credentials" | jq -r '.access_token')

# 2. Query for the site ID
curl -s "https://graph.microsoft.com/v1.0/sites/{your-tenant}.sharepoint.com:/sites/{site-name}" \
  -H "Authorization: Bearer $TOKEN" | jq '.id'
```

Replace `{tenant-id}`, `{client-id}`, and `{client-secret}` with the values from steps 1-2.

**Option C: Browse in SharePoint admin**

1. Go to the [SharePoint admin center](https://admin.microsoft.com/sharepoint) > **Sites** > **Active sites**.
2. Click on a site. The URL in the details panel contains the site path (e.g., `/sites/Engineering`).
3. Use that path with Option A or B above to get the full site ID.

#### 5. Configure the connector

You can configure connectors entirely via environment variables (recommended for multi-environment setups) or via a JSON file.

**Option A: Environment variables (recommended)**

Add these to your `.env` file. The `_TYPE` variable triggers auto-discovery:

```dotenv
CONNECTOR_TEAMSP_TYPE=sharepoint
CONNECTOR_TEAMSP_TENANT_ID=your-tenant-id-from-step-1
CONNECTOR_TEAMSP_CLIENT_ID=your-client-id-from-step-1
CONNECTOR_TEAMSP_CLIENT_SECRET=your-secret-from-step-2
CONNECTOR_TEAMSP_SITE_IDS=your-site-id-from-step-4
CONNECTOR_TEAMSP_FOLDER_PATHS=General,Knowledge Base
CONNECTOR_TEAMSP_DISPLAY_NAME=Team SharePoint
CONNECTOR_TEAMSP_SYNC_INTERVAL_HOURS=6
CONNECTOR_TEAMSP_SCOPE=global
```

The name (`TEAMSP` above) can be anything — it becomes the connector's internal identifier. Use **semicolons** for `SITE_IDS` and `DRIVE_IDS` (because site IDs contain commas). Use commas for `FOLDER_PATHS` and `FILE_EXTENSIONS`.

**Option B: JSON file**

```bash
cp connectors.json.example connectors.json
```

Edit `connectors.json`:

```json
{
  "connectors": [
    {
      "name": "teamsp",
      "type": "sharepoint",
      "display_name": "Team SharePoint",
      "tenant_id": "your-tenant-id-from-step-1",
      "client_id": "your-client-id-from-step-1",
      "site_ids": ["your-site-id-from-step-4"],
      "folder_paths": ["General", "Knowledge Base"],
      "sync_interval_hours": 6,
      "scope": "global"
    }
  ]
}
```

The client secret is still set via env var: `CONNECTOR_TEAMSP_CLIENT_SECRET=your-secret`.

> **Note:** If both env vars and JSON define a connector with the same name, the env var version takes priority.

**How the config maps to SharePoint's structure:**

```
SharePoint Site (SITE_IDS)
 ├── Document Library "Documents"       ← auto-discovered
 │    ├── General/                      ← matched by FOLDER_PATHS
 │    ├── Knowledge Base/               ← matched by FOLDER_PATHS
 │    └── Archive/                      ← skipped (not in FOLDER_PATHS)
 ├── Document Library "Project Files"   ← auto-discovered
 │    ├── General/                      ← matched
 │    └── Specs/                        ← skipped
 └── Document Library "Shared Docs"     ← auto-discovered
      └── ...
```

- **`SITE_IDS`** — which SharePoint sites to crawl (semicolon-separated if multiple). All document libraries within each site are discovered automatically.
- **`DRIVE_IDS`** — (optional, semicolon-separated) restrict to specific document libraries by ID. If omitted, all libraries in the site are crawled.
- **`FOLDER_PATHS`** — limit to specific top-level folders within each library (e.g., `General,Knowledge Base`). If omitted, the entire library is crawled. The filter applies across all libraries.
- **`SYNC_INTERVAL_HOURS`** — how often to re-sync (only new/modified files are re-ingested)
- **`SCOPE`** — `"global"` makes documents visible to everyone

#### 6. Restart the bot

```bash
docker compose restart bot
```

On startup you should see logs like:
```
bot-1  | INFO src.connectors.config: Loaded connector: team_sharepoint (type=sharepoint)
bot-1  | INFO src.connectors.sharepoint: SharePoint connector 'team_sharepoint' authenticated
bot-1  | INFO src.connectors.sync: Connector 'team_sharepoint' sync complete: 42/42 documents synced
```

After the initial sync, the bot will re-sync every N hours (per `sync_interval_hours`). Only new or modified documents are re-ingested.

#### Supported file types

| Extension | Parser |
|-----------|--------|
| `.docx` | Word documents (paragraphs + tables) |
| `.pdf` | PDF text extraction |
| `.xlsx` | Excel spreadsheets (all sheets, cell values) |
| `.pptx` | PowerPoint presentations (slide text) |
| `.txt`, `.md`, `.csv`, `.json`, `.log` | Plain text |

Files larger than `max_file_size_mb` (default 20 MB) are skipped.

#### How it appears in answers

When users ask questions, SharePoint-sourced knowledge is searched alongside Slack learnings. Source citations show `[SharePoint]` badges with direct links:

```
- [SharePoint] Johan (2026-03-01): View in SharePoint
- Alice (2026-03-05): View message
```

### Connect Azure DevOps (optional)

KnowledgeBase can query Azure DevOps in real-time for work items, pull requests, and pipeline status. It can also periodically sync wiki pages into the knowledge graph.

#### Authentication options

**Option A: Personal Access Token (recommended — simplest)**

1. In Azure DevOps, click your profile icon (top right) > **Personal access tokens**.
2. Click **New Token**.
3. Configure:
   - **Name**: `KnowledgeBase` (or anything)
   - **Organization**: select your org
   - **Expiration**: max (1 year)
   - **Scopes**: select **Custom defined**, then grant **Read** on:

   | Scope | Access | Why |
   |-------|--------|-----|
   | **Work Items** | Read | Query open tasks, bugs, sprint items |
   | **Code** | Read | List pull requests |
   | **Build** | Read | Pipeline/build status and results |
   | **Wiki** | Read | Sync wiki pages (only needed if `SYNC_WIKIS=true`) |

4. Click **Create** and copy the token.

> All scopes are **read-only**. The bot never writes to Azure DevOps.

**Option B: Azure AD Service Principal (reuse your SharePoint app)**

If you already registered an Azure AD app for SharePoint, you can reuse it:

1. In the Azure Portal, go to your app registration > **API permissions** > **Add a permission**.
2. Under **APIs my organization uses**, search for **Azure DevOps** (resource ID `499b84ac-1321-427f-aa17-267ca6975798`).
3. Add the **`user_impersonation`** delegated permission.
4. Click **Grant admin consent for [your org]**.
5. In Azure DevOps: go to **Organization Settings** > **Users** > **Add users**.
6. Add your service principal (search by the app's display name) and assign it to your project(s) with **Basic** or **Stakeholder** access.

#### Configure via env vars

```dotenv
AZURE_DEVOPS_ORG=myorg
AZURE_DEVOPS_PROJECTS=globalConnectivity,assetTracker

# Optional: friendly names for projects (case-insensitive matching)
# Format: Alias:DevOpsProject,Alias2:DevOpsProject2
AZURE_DEVOPS_PROJECT_ALIASES=Oxiom:globalConnectivity,Tracker:assetTracker

# Option A: PAT auth (needs Work Items Read & Write for creating tasks)
AZURE_DEVOPS_PAT=your-personal-access-token

# Option B: Service principal auth (can reuse SharePoint app credentials)
# AZURE_DEVOPS_TENANT_ID=your-tenant-id
# AZURE_DEVOPS_CLIENT_ID=your-client-id
# AZURE_DEVOPS_CLIENT_SECRET=your-client-secret

# Optional: sync DevOps wiki pages into the knowledge graph
# AZURE_DEVOPS_SYNC_WIKIS=true
# AZURE_DEVOPS_WIKI_SYNC_INTERVAL_HOURS=6
```

At startup, the bot validates project names against the Azure DevOps API and resolves them to their correct casing. Any casing in the env var works.

Restart the bot after adding the env vars:

```bash
docker compose restart bot
```

#### What you can ask

Once configured, the bot auto-detects DevOps questions by keyword and queries the API live:

| Example question | What it queries |
|-----------------|-----------------|
| `What are the open PRs?` | Active pull requests (all projects) |
| `Which PRs does Johan have?` | PRs filtered by person |
| `What PRs in Oxiom?` | PRs in a specific project (alias or real name) |
| `Any failed pipelines?` | Recent failed builds |
| `What's running in CI?` | In-progress builds |
| `What's in the current sprint?` | Current iteration work items |
| `Show open bugs` | Open work items |
| `create task: Fix the sensor` | Creates a Task in the default project |
| `create bug in Oxiom: Login crash` | Creates a Bug in a specific project |

Results include work item IDs, assignees, PR reviewers, branch names, and links back to Azure DevOps. Queries automatically span all configured projects unless a specific project is mentioned. Person names are extracted from the question for filtering.

#### Wiki sync

When `AZURE_DEVOPS_SYNC_WIKIS=true`, all wiki pages are periodically ingested into the knowledge graph. This means wiki content shows up in regular knowledge base answers with `[DevOps Wiki]` source badges — no special syntax needed.

### Invite the bot to channels

The bot only sees messages in channels where it's been invited. In each channel:

```
/invite @KnowledgeBot
```

### Change database passwords

If you change `NEO4J_PASSWORD` or `DB_PASSWORD` after the first run, you need to reset the database volumes:

```bash
docker compose down -v
docker compose up -d
```

> **Warning:** `-v` deletes all data. Only do this if you intentionally want a fresh start.

---

## Running multiple instances on the same machine

You can run separate KnowledgeBase stacks for different organizations on a single host. Each instance needs its own `.env` with:

1. **Different API credentials** (each org has its own Slack app + tokens)
2. **A unique `COMPOSE_PROJECT_NAME`** (isolates containers, networks, and volumes)
3. **Non-colliding host ports** (only matters for ports exposed to the host)

### What would collide with the defaults

| Resource | Default | Why it collides |
|---|---|---|
| Neo4j browser port | `7474` | Two containers can't both bind to the same host port |
| Neo4j bolt port | `7687` | Same reason |
| PostgreSQL port | `5432` | Same reason |
| Web dashboard port | `8000` | Same reason (only if `--profile web` is used) |
| Docker volumes | `neo4j_data`, `pg_data` | Compose prefixes with project name — only collides if the name is the same |
| Docker network | auto-created | Same as volumes - scoped to project name |

The internal container-to-container wiring (`bolt://neo4j:7687`, `postgresql://...@postgres:5432/...`) is unaffected - those use Docker's internal DNS within each project's network and never touch the host.

### Example: two instances side by side

Create two directories (or just two `.env` files - you can use `--env-file` to point at them):

**Instance 1** - `.env.acme`:
```dotenv
COMPOSE_PROJECT_NAME=kb-acme

SLACK_BOT_TOKEN=xoxb-acme-...
SLACK_APP_TOKEN=xapp-acme-...
ANTHROPIC_API_KEY=sk-ant-...
VOYAGE_API_KEY=pa-...

# Default ports (first instance keeps the defaults)
NEO4J_HTTP_PORT=7474
NEO4J_BOLT_PORT=7687
POSTGRES_PORT=5432
WEB_PORT=8000
```

**Instance 2** - `.env.globex`:
```dotenv
COMPOSE_PROJECT_NAME=kb-globex

SLACK_BOT_TOKEN=xoxb-globex-...
SLACK_APP_TOKEN=xapp-globex-...
ANTHROPIC_API_KEY=sk-ant-...
VOYAGE_API_KEY=pa-...

# Shifted ports (avoid collision with instance 1)
NEO4J_HTTP_PORT=7475
NEO4J_BOLT_PORT=7688
POSTGRES_PORT=5433
WEB_PORT=8001
```

Start them:
```bash
docker compose --env-file .env.acme up -d
docker compose --env-file .env.globex up -d

# With web dashboard on one or both:
docker compose --env-file .env.acme --profile web up -d
```

Manage them independently:
```bash
docker compose --env-file .env.acme logs -f bot
docker compose --env-file .env.globex down
```

This gives you fully isolated stacks — separate Neo4j graphs, separate PostgreSQL databases, separate Slack connections, and optionally separate dashboards at `:8000` and `:8001`.

### Can they share an Anthropic or Voyage AI key?

Yes. The Anthropic and Voyage AI keys are stateless API keys - they don't store any per-organization data. If both orgs bill to the same account that's fine. Only the Slack tokens **must** differ (they're tied to a specific Slack workspace).

---

## Troubleshooting

| Problem | Fix |
|---|---|
| Bot container exits immediately | Check `docker compose logs bot`. Usually a missing or invalid token. |
| `Graphiti initialized` never appears | Neo4j may still be starting. The bot waits for the health check but large first-run APOC plugin installs can be slow. Wait and retry. |
| `Connection refused` to Neo4j or PostgreSQL | Make sure you're not running local Neo4j/PostgreSQL on the same ports (7687, 5432). Stop them or change the compose port mappings. |
| Slack says "This app can't be reached" | Ignore it - Socket Mode doesn't use HTTP. Check the bot logs; if you see "Slack bot is running" it's connected. |
| Bot doesn't respond to @mentions | Verify the `app_mention` event subscription is enabled and the bot is invited to the channel. |
| Bot doesn't respond to DMs | Verify **Messages Tab** is enabled in App Home settings and `message.im` is subscribed. |
| Port already in use (multi-instance) | Set `NEO4J_HTTP_PORT`, `NEO4J_BOLT_PORT`, `POSTGRES_PORT`, `WEB_PORT` to unused ports in the second instance's `.env`. |

---

## Summary of all environment variables

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `SLACK_BOT_TOKEN` | Yes | - | Slack Bot User OAuth Token |
| `SLACK_APP_TOKEN` | Yes | - | Slack App-Level Token (Socket Mode) |
| `ANTHROPIC_API_KEY` | Yes | - | Claude API key |
| `GOOGLE_API_KEY` | No | *(disabled)* | Google Gemini API key (enables cheap intent/extraction models) |
| `VOYAGE_API_KEY` | Yes | - | Voyage AI embeddings key |
| `NEO4J_PASSWORD` | No | `changeme` | Neo4j database password |
| `DB_PASSWORD` | No | `changeme` | PostgreSQL database password |
| `DIGEST_CHANNEL_ID` | No | *(disabled)* | Slack channel ID for global weekly briefing (also triggerable via `@bot digest`) |
| `DIGEST_PROJECT_CHANNELS` | No | *(disabled)* | Per-project digests + PR nudges: `Oxiom:C0123ABC,Cloo:C0456DEF` |
| `PR_NUDGE_DAY` | No | `mon-fri` | Days for PR review nudge (APScheduler `day_of_week`: `mon-fri`, `mon,wed,fri`, `0-4`) |
| `PR_NUDGE_HOUR` | No | `10` | Hour (UTC) for PR review nudge |
| `PR_NUDGE_MINUTE` | No | `30` | Minute for PR review nudge |
| `DIGEST_CRON_DAY` | No | `mon` | Day of week for briefing |
| `DIGEST_CRON_HOUR` | No | `9` | Hour (UTC) for briefing |
| `COMPOSE_PROJECT_NAME` | No | *(directory name)* | Isolates multi-instance deployments |
| `NEO4J_HTTP_PORT` | No | `7474` | Host port for Neo4j browser |
| `NEO4J_BOLT_PORT` | No | `7687` | Host port for Neo4j bolt |
| `POSTGRES_PORT` | No | `5432` | Host port for PostgreSQL |
| `WEB_PORT` | No | `8000` | Host port for web dashboard |
| `INTENT_MODEL` | No | `gemini-2.5-flash` | Model for intent classification (Gemini — cheapest) |
| `EXTRACTION_MODEL` | No | `gemini-2.5-flash` | Model for Graphiti entity extraction (Gemini — cheapest) |
| `SYNTHESIS_MODEL` | No | `claude-sonnet-4-6` | Model for user-facing answer synthesis (Sonnet 4.6 — highest quality) |
| `SQL_MODEL` | No | `claude-haiku-4-5-20251001` | Model for SQL generation (Haiku 4.5 — good reasoning, low cost) |
| `EXTERNAL_DB_CONFIG_PATH` | No | `external_databases.json` | Path to external DB config file |
| `EXT_DB_<NAME>_URL` | No | - | Connection URL for each external database (use read-only users) |
| `CONNECTOR_CONFIG_PATH` | No | `connectors.json` | Path to JSON connector config (alternative to env vars) |
| `CONNECTOR_<NAME>_TYPE` | No | - | Connector type (e.g. `sharepoint`) — triggers auto-discovery |
| `CONNECTOR_<NAME>_TENANT_ID` | No | - | Azure AD tenant ID (SharePoint) |
| `CONNECTOR_<NAME>_CLIENT_ID` | No | - | Azure AD app client ID (SharePoint) |
| `CONNECTOR_<NAME>_CLIENT_SECRET` | No | - | Azure AD app client secret (SharePoint) |
| `CONNECTOR_<NAME>_SITE_IDS` | No | - | Semicolon-separated SharePoint site IDs |
| `CONNECTOR_<NAME>_FOLDER_PATHS` | No | - | Comma-separated folder paths to crawl |
| `CONNECTOR_<NAME>_SYNC_INTERVAL_HOURS` | No | `6` | Hours between sync runs |
| `AZURE_DEVOPS_ORG` | No | - | Azure DevOps organization name |
| `AZURE_DEVOPS_PROJECTS` | No | - | Comma-separated project names (validated at boot) |
| `AZURE_DEVOPS_PROJECT_ALIASES` | No | - | Friendly name mapping: `Oxiom:globalConnectivity,Tracker:assetTracker` |
| `AZURE_DEVOPS_PAT` | No | - | Personal Access Token (Work Items Read & Write, Code, Build, Wiki) |
| `AZURE_DEVOPS_TENANT_ID` | No | - | Azure AD tenant (service principal auth) |
| `AZURE_DEVOPS_CLIENT_ID` | No | - | Azure AD client ID (service principal auth) |
| `AZURE_DEVOPS_CLIENT_SECRET` | No | - | Azure AD client secret (service principal auth) |
| `AZURE_DEVOPS_SYNC_WIKIS` | No | `false` | Sync DevOps wiki pages into knowledge graph |
| `AZURE_DEVOPS_WIKI_SYNC_INTERVAL_HOURS` | No | `6` | Hours between wiki sync runs |
| `MONITOR_NEWS_CHANNEL` | No | *(disabled)* | Slack channel for monitor news posts (or set at runtime via `monitor channel #channel`) |
| `MONITOR_DEFAULT_INTERVAL_HOURS` | No | `3` | Default check interval for new monitors |

All internal service wiring (database URIs, hostnames) is hardcoded in `docker-compose.yml` — you never need to set them. The port variables above only control which **host** ports are mapped.

### Data and logs on disk

- **Databases** use Docker named volumes (`neo4j_data`, `pg_data`) — Docker manages permissions automatically. For multi-instance setups, `COMPOSE_PROJECT_NAME` prefixes the volume names.
- **Application logs** are bind-mounted to `./logs/bot/` and `./logs/web/` on the host.

Docker log rotation is configured (5 x 10 MB per container). Application log files also rotate (5 x 10 MB). Maximum total log footprint: ~300 MB per instance.

```bash
# Live Docker logs
docker compose logs -f bot

# Persistent log files on host
tail -f ./logs/bot/bot.log
```
