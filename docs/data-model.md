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
| original_text | TEXT | Original Slack message |
| scope | VARCHAR(20) | 'global', 'channel', 'private' |
| channel_id | VARCHAR(50) | Slack channel ID |
| author_id | VARCHAR(50) | Slack user ID |
| author_name | VARCHAR(100) | Display name |
| source_msg_ts | VARCHAR(50) | Slack message timestamp |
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

### bot_config
| Column | Type | Description |
|---|---|---|
| key | VARCHAR(100) PK | Config key |
| value | TEXT | Config value |
| updated_at | TIMESTAMPTZ | Last update |
