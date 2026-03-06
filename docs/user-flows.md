# User Flows

## Adding a Learning

```
User: @KnowledgeBot Acme Corp switched to quarterly billing, needs PDF invoices
Bot: [processing indicator]
Bot: Got it! Learned: Acme Corp switched to quarterly billing...
     ID: abc-123 | Scope: global
```

**What happens:**
1. Intent classifier detects LEARNING
2. Graphiti extracts entities (Acme Corp, quarterly billing, PDF invoices)
3. Creates entity nodes and relationships in Neo4j
4. Stores metadata in PostgreSQL
5. Confirms in thread

## Asking a Question

```
User: @KnowledgeBot What's Acme's billing setup?
Bot: [searching indicator]
Bot: Acme Corp uses quarterly billing and requires PDF invoices.
```

Add "with sources" for citations:
```
User: @KnowledgeBot What do we know about Acme? with sources
Bot: Acme uses quarterly billing (by @alice, 2025-01-15) and needs PDF invoices (by @bob, 2025-01-20).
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

The bot auto-detects which database to query based on keywords in your question. You can also target a specific database explicitly:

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
4. Results are combined with team knowledge for a natural answer

**Safety:** Only SELECT queries are allowed. Sensitive columns (passwords, tokens, SSN, etc.) are blocked at both schema and query levels. Queries have timeouts and row limits.

**Setup:** See the `external_databases.example.json` file and set `EXT_DB_<NAME>_URL` env vars. The feature is silently disabled when no config is present.

## Greetings & Thanks

The bot responds naturally to casual messages without hitting the LLM:
```
User: @KnowledgeBot hey!
Bot: Hey! I'm KnowledgeBot — your team's knowledge bot. Tell me something to remember, or ask me a question!

User: @KnowledgeBot thanks
Bot: You're welcome!
```
