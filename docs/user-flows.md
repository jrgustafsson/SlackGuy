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

## Learning from a Thread

Use inside any Slack thread to ingest the entire conversation:
```
User (in thread): @KnowledgeBot learn this thread
Bot: [reading thread and processing]
Bot: Got it! Thread with 8 messages
     ID: def-456 | Scope: global
```

Great for capturing post-mortems, debug sessions, and customer call notes.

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

## Weekly Digest

Posted automatically (configurable day/time):
```
Bot (in #knowledge): Weekly Knowledge Digest (15 new learnings)
  - Customer insights: 5 new learnings about Acme, Northwind...
  - Device issues: 3 learnings about GW-04 firmware...
  - New entities discovered: Northwind, OTA v2.1, MQTT broker
```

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

Ask about work items, PRs, and pipelines:
```
User: @KnowledgeBot What are the open PRs?
Bot: There are 3 open pull requests:
     1. PR #142: Fix sensor timeout (by @alice, reviewers: @bob) — link
     ...
```

Wiki pages (when sync is enabled) are searchable through regular knowledge base queries — no special syntax needed. Source citations show DevOps Wiki badges with links.

## Greetings & Thanks

The bot responds naturally to casual messages without hitting the LLM:
```
User: @KnowledgeBot hey!
Bot: Hey! I'm KnowledgeBot — your team's knowledge bot. Tell me something to remember, or ask me a question!

User: @KnowledgeBot thanks
Bot: You're welcome!
```
