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


def help_blocks(name: str = "KnowledgeBot") -> list[dict]:
    mention = f"@{name}"
    return [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"{name} — Team Knowledge Hub"},
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "I store and connect everything your team learns — "
                    "customer details, device issues, debug findings, and more.\n"
                    "Just tell me something or ask me a question."
                ),
            },
        },
        {"type": "divider"},
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*:speech_balloon: Log knowledge*\n"
                    "Mention me with any fact, insight, or update:\n"
                    f"• `{mention} Acme Corp switched to quarterly billing`\n"
                    f"• `{mention} Sensor GW-04 drops MQTT when firmware < 2.1`\n"
                    f"• `{mention} Customer Northwind prefers PDF invoices`\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*:mag: Ask questions*\n"
                    f"• `{mention} What do we know about Acme?`\n"
                    f"• `{mention} Which devices had firmware issues this month?`\n"
                    f"• `{mention} What's Northwind's billing setup?`\n"
                    "Append `with sources` for author/date citations.\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*:link: Discover connections*\n"
                    f"• `{mention} What connects Acme to gateway failures?`\n"
                    f"• `{mention} What connects sensor GW-04 to MQTT drops?`\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*:books: Catch up on a topic*\n"
                    f"• `{mention} catch me up on Acme`\n"
                    f"• `{mention} catch me up on OTA update issues`\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*:thread: Learn from a thread*\n"
                    f"Reply `{mention} learn from this thread` inside any thread to "
                    "ingest the whole conversation — great for post-mortems and debug sessions.\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*:ear: Passive channel listening*\n"
                    f"• `{mention} listen here` — silently learn every message in this channel\n"
                    f"• `{mention} stop listening` — turn off passive learning\n"
                    "Useful for auto-capturing #incidents, #field-reports, or #customer-feedback.\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*:file_folder: Manage learnings*\n"
                    f"• `{mention} list my learnings`\n"
                    f"• `{mention} list learnings about \"Acme\"`\n"
                    f"• `{mention} update learning <id> \"corrected text\"`\n"
                    f"• `{mention} delete learning <id>`\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*:bar_chart: Stats & Export*\n"
                    f"• `{mention} stats` — total, weekly, and your personal count\n"
                    f"• `{mention} export` — dump all learnings as JSON\n"
                ),
            },
        },
        {"type": "divider"},
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": "DM me for private notes only you can query. | Say `help` to show this again.",
                },
            ],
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
