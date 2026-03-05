from src.db.models import Learning


def learning_confirmation(learning: Learning, summary: str) -> list[dict]:
    return [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f":brain: *Got it!* {summary}",
            },
        },
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"ID: `{learning.id}` | Scope: {learning.scope}",
                },
            ],
        },
    ]


def answer_blocks(answer: str) -> list[dict]:
    return [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": answer,
            },
        },
    ]


def learning_list_blocks(learnings: list[Learning], title: str = "Learnings") -> list[dict]:
    blocks: list[dict] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": title},
        },
    ]

    if not learnings:
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": "_No learnings found._"},
        })
        return blocks

    for lr in learnings:
        text = lr.original_text
        if len(text) > 200:
            text = text[:197] + "..."
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"*{lr.author_name or lr.author_id}* ({lr.created_at.strftime('%Y-%m-%d')}):\n{text}",
            },
            "accessory": {
                "type": "button",
                "text": {"type": "plain_text", "text": "Details"},
                "value": str(lr.id),
                "action_id": "learning_details",
            },
        })

    return blocks


def error_block(message: str) -> list[dict]:
    return [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f":warning: {message}",
            },
        },
    ]


def help_blocks() -> list[dict]:
    return [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": "KnowledgeBot Help"},
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*Add a learning:*\n"
                    "`@KnowledgeBot Customer Acme prefers quarterly billing`\n\n"
                    "*Ask a question:*\n"
                    "`@KnowledgeBot What do we know about Acme?`\n"
                    "Add `with sources` for citations.\n\n"
                    "*Find connections:*\n"
                    "`@KnowledgeBot What connects Acme to billing issues?`\n\n"
                    "*Catch up on a topic:*\n"
                    "`@KnowledgeBot catch me up on product features`\n\n"
                    "*Manage learnings:*\n"
                    "`@KnowledgeBot list my learnings`\n"
                    "`@KnowledgeBot list learnings about \"Acme\"`\n"
                    "`@KnowledgeBot update learning <id> \"new text\"`\n"
                    "`@KnowledgeBot delete learning <id>`\n\n"
                    "*Export:*\n"
                    "`@KnowledgeBot export`\n\n"
                    "You can also DM me directly for private learnings!"
                ),
            },
        },
    ]


def digest_blocks(digest_text: str, count: int) -> list[dict]:
    return [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"Weekly Knowledge Digest ({count} new learnings)"},
        },
        {
            "type": "section",
            "text": {"type": "mrkdwn", "text": digest_text},
        },
    ]
