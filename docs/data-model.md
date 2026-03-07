# Data Model

## Neo4j (via Graphiti)

Graphiti automatically manages:

- **Entity nodes**: People, customers, products, features, processes
- **Episodic nodes**: Each learning message with metadata
- **Relationship edges**: "uses", "prefers", "reported_issue_with", etc.
- **Fact nodes**: Extracted factual statements linked to source episodes

## PostgreSQL

### learnings
| Column | Type | Description |
|---|---|---|
| id | UUID PK | Primary key |
| graphiti_ep_id | VARCHAR(200) | Graphiti episode reference |
| original_text | TEXT | Original message text |
| scope | VARCHAR(20) | 'global', 'channel', 'private' |
| channel_id | VARCHAR(50) | Slack channel ID |
| author_id | VARCHAR(50) | Slack user ID |
| author_name | VARCHAR(100) | Display name |
| source_msg_ts | VARCHAR(50) | Slack message timestamp |
| source_url | VARCHAR(500) | URL to source (Slack message, SharePoint doc, DevOps wiki) |
| source_type | VARCHAR(50) | Origin: 'slack', 'sharepoint', 'azure_devops' |
| created_at | TIMESTAMPTZ | Creation time |
| updated_at | TIMESTAMPTZ | Last update |
| is_deleted | BOOLEAN | Soft delete flag |

### query_log
| Column | Type | Description |
|---|---|---|
| id | UUID PK | Primary key |
| question | TEXT | User's question |
| answer | TEXT | Bot's answer |
| user_id | VARCHAR(50) | Slack user ID |
| channel_id | VARCHAR(50) | Channel where asked |
| feedback | SMALLINT | 1=good, -1=bad, NULL=none |
| response_time_ms | INT | Response latency |
| created_at | TIMESTAMPTZ | When queried |

### reminders
| Column | Type | Description |
|---|---|---|
| id | UUID PK | Primary key |
| user_id | VARCHAR(50) | Slack user ID |
| channel_id | VARCHAR(50) | Channel where reminder was set |
| thread_ts | VARCHAR(50) | Thread timestamp (for source link) |
| reminder_text | TEXT | What to remind about |
| source_url | VARCHAR(500) | Link back to original message |
| remind_at | TIMESTAMPTZ | When to fire |
| created_at | TIMESTAMPTZ | When created |
| is_delivered | BOOLEAN | Whether it's been sent |

### connector_documents
| Column | Type | Description |
|---|---|---|
| id | UUID PK | Primary key |
| connector_name | VARCHAR(100) | Connector identifier (e.g. 'teamsp') |
| external_id | VARCHAR(500) | External document ID (unique per connector) |
| external_url | VARCHAR(1000) | URL to original document |
| title | VARCHAR(500) | Document title (or content hash for wiki pages) |
| last_modified | VARCHAR(100) | External last-modified timestamp |
| last_synced | TIMESTAMPTZ | When last synced into knowledge base |
| learning_id | UUID | Reference to the learning created from this document |

### bot_config
| Column | Type | Description |
|---|---|---|
| key | VARCHAR(100) PK | Config key (e.g. 'listen_channel:C123') |
| value | TEXT | Config value |
| updated_at | TIMESTAMPTZ | Last update |
