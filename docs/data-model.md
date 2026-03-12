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

### monitor_items
| Column | Type | Description |
|---|---|---|
| id | UUID PK | Primary key |
| monitor_name | VARCHAR(100) | References monitor config name |
| external_id | VARCHAR(500) | URL hash or RSS GUID |
| content_hash | VARCHAR(64) | SHA-256 for change detection |
| title | VARCHAR(500) | Item title |
| url | VARCHAR(1000) | Item URL |
| relevance_score | FLOAT | LLM relevance score (0.0–1.0) |
| was_posted | BOOLEAN | Whether item was posted to news channel |
| learning_id | UUID | Reference to Learning record (if ingested) |
| first_seen | TIMESTAMPTZ | When first fetched |

Unique constraint on `(monitor_name, external_id)`.

Monitor configurations are stored in the `bot_config` table with key prefix `monitor_feed:` and JSON-serialized values.

### token_usage
| Column | Type | Description |
|---|---|---|
| id | UUID PK | Primary key |
| operation | VARCHAR(50) | Operation type (e.g. 'intent', 'query_synthesis', 'monitor_score', 'digest') |
| model | VARCHAR(100) | LLM model used |
| input_tokens | INT | Input/prompt tokens consumed |
| output_tokens | INT | Output/completion tokens consumed |
| cached_tokens | INT | Tokens served from prompt cache (Anthropic) |
| created_at | TIMESTAMPTZ | When the call was made |

Indexed on `created_at` and `operation`.

### task_runs
| Column | Type | Description |
|---|---|---|
| id | UUID PK | Primary key |
| task_name | VARCHAR(100) | References task config name |
| ran_at | TIMESTAMPTZ | When the task ran |
| status | VARCHAR(20) | 'success', 'error', or 'no_data' |
| alerted | BOOLEAN | Whether an alert was posted to Slack |
| summary | TEXT | LLM-generated summary of the run |
| error_message | TEXT | Error details (if status='error') |
| tokens_used | INT | LLM tokens consumed |

Indexed on `task_name` and `ran_at`. Rows older than 30 days are auto-cleaned.

Task configurations are stored in the `bot_config` table with key prefix `scheduled_task:` and JSON-serialized values.

### bot_config
| Column | Type | Description |
|---|---|---|
| key | VARCHAR(100) PK | Config key (e.g. 'listen_channel:C123', 'monitor_feed:acme-news', 'scheduled_task:my-task') |
| value | TEXT | Config value |
| updated_at | TIMESTAMPTZ | Last update |
