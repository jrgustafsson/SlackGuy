# User Flows

## Adding a Learning

```
User: @KnowledgeBot Customer Acme prefers quarterly billing and always needs PDF invoices

Bot: [processing indicator]
Bot: Got it! Learned: Customer Acme prefers quarterly billing...
     ID: abc-123 | Scope: global
```

**What happens:**
1. Intent classifier detects LEARNING
2. Graphiti extracts entities (Acme, quarterly billing, PDF invoices)
3. Creates entity nodes and relationships in Neo4j
4. Stores metadata in PostgreSQL
5. Confirms in thread

## Asking a Question

```
User: @KnowledgeBot What do we know about Acme's billing preferences?

Bot: [searching indicator]
Bot: Acme prefers quarterly billing and always needs PDF invoices.
```

Add "with sources" for citations:
```
User: @KnowledgeBot What do we know about Acme? with sources

Bot: Acme prefers quarterly billing (by @alice, 2025-01-15) and needs PDF invoices (by @bob, 2025-01-20).
```

## Discovering Relationships

```
User: @KnowledgeBot What connects Acme to our product issues?

Bot: [searching for connections]
Bot: Acme reported 3 issues with Product X: ...
```

## CRUD Operations

```
@KnowledgeBot list my learnings
@KnowledgeBot list learnings about "Acme"
@KnowledgeBot update learning <id> "corrected text"
@KnowledgeBot delete learning <id>
@KnowledgeBot export
```

## Catch-Up Mode

```
User: @KnowledgeBot catch me up on product features

Bot: [preparing briefing]
Bot: ## Product Features Overview
     ### Feature A
     ...
     ### Feature B
     ...
```

## Private Learnings (DM)

DM the bot directly for private learnings:
```
User (DM): The budget for Project X is $500k
Bot: Got it! Learned: The budget for Project X... | Scope: private
```

## Weekly Digest

Posted automatically every Monday at 9am:
```
Bot (in #knowledge): Weekly Knowledge Digest (15 new learnings)
  - Customer insights: 5 new learnings about Acme, BigCorp...
  - Product updates: 3 learnings about Feature X...
  - New entities discovered: Acme, BigCorp, Feature X
```
