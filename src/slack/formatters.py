import re
from datetime import datetime, timezone

from src.db.models import Learning


def _slack_format(text: str) -> str:
    """Convert GitHub-flavored markdown to Slack mrkdwn format."""
    # Strip language identifiers from fenced code blocks: ```python → ```
    text = re.sub(r"```[a-zA-Z0-9_+-]+\s*\n", "```\n", text)
    # Convert **bold** to *bold* (Slack uses single asterisks for bold)
    text = re.sub(r"\*\*(.+?)\*\*", r"*\1*", text)
    # Convert ### Header / ## Header / # Header to *Header* (bold line)
    text = re.sub(r"^#{1,6}\s+(.+)$", r"*\1*", text, flags=re.MULTILINE)
    return text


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
    return _split_text_blocks(answer)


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
        short_id = str(lr.id)[:8]
        blocks.append({
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"`{short_id}` *{lr.author_name or lr.author_id}* ({lr.created_at.strftime('%Y-%m-%d')}):\n{text}",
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
                    f"• `{mention} Acme uses billing X, can you save that?` — implicit save works too\n"
                    "*Visibility:* @mention in a channel = visible to everyone. "
                    "DM = private (only you can query it). "
                    "Use `global:` or `public:` prefix in DMs to make it public "
                    "(e.g. `global: Acme switched to quarterly billing`).\n"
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
                    f"• `{mention} Tell me about the billing setup`\n"
                    f"• `{mention} kb: what is component J4 on the tracker?` — force knowledge base search\n"
                    "Answers always include source links with dates for traceability.\n"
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
                    "*:briefcase: Meeting prep*\n"
                    f"• `{mention} prep meeting with Acme`\n"
                    f"• `{mention} meeting prep Oxiom`\n"
                    "Generates a briefing from KB, CRM, DevOps, and monitors.\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*:thread: Learn from threads & URLs*\n"
                    f"• Reply `{mention} learn from this thread` inside any thread to "
                    "ingest the whole conversation\n"
                    f"• `{mention} learn from https://...` — ingest a web page, SharePoint doc, "
                    "or DevOps wiki/repo file\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*:clipboard: Action points*\n"
                    f"Extract action items from meeting notes or threads:\n"
                    f"• Reply `{mention} action points` in a thread to extract from the conversation\n"
                    f"• `{mention} action points <paste meeting notes>` for inline text\n"
                    "Identifies assignees from @mentions and deadlines. Notes are also saved as a learning.\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*:alarm_clock: Reminders*\n"
                    "_One-time:_\n"
                    f"• `{mention} remind me in 30 minutes to check the deploy`\n"
                    f"• `{mention} remind me tomorrow to follow up with Northwind`\n"
                    "_Recurring:_\n"
                    f"• `{mention} remind me the 12th every month to send invoices`\n"
                    f"• `{mention} remind me every Monday about the standup`\n"
                    f"• `{mention} remind me daily at 9 to check the dashboard`\n"
                    "_Channel reminders (posted in channel):_\n"
                    f"• `{mention} remind here every Monday about the standup`\n"
                    f"• `{mention} remind channel the 1st every month about the report`\n"
                    "_Manage:_\n"
                    f"• `{mention} list reminders` — see your active reminders\n"
                    f"• `{mention} cancel reminder <id>` — cancel a reminder\n"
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
                    "*:floppy_disk: Query external databases*\n"
                    "Ask questions about live data — I'll auto-detect which database to query:\n"
                    f"• `{mention} How many active customers do we have?`\n"
                    f"• `{mention} What's the fleet status?`\n"
                    f"• `{mention} query crm: top 10 accounts by revenue`\n"
                    "Use `query <db>: <question>` to target a specific database.\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*:rocket: Azure DevOps*\n"
                    "Ask about work items, PRs, and pipelines — queries all projects:\n"
                    f"• `{mention} Which PRs does Johan have in Oxiom?` — filter by person and project\n"
                    f"• `{mention} Which remaining tasks does Alice have in Oxiom?`\n"
                    f"• `{mention} Any failed pipelines?`\n"
                    f"• `{mention} What's in the current sprint?`\n"
                    f"• `{mention} open prs` or `{mention} pr status Oxiom` — quick PR overview with links\n"
                    f"Create work items directly:\n"
                    f"• `{mention} create task: Fix sensor timeout in GW-04`\n"
                    f"• `{mention} create bug in Oxiom: Login crashes on Safari`\n"
                    "Supports: `task`, `bug`, `issue`, `user story`, `feature`.\n"
                    "Use `in <project>` to target a specific project (alias or real name).\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*:chart_with_upwards_trend: Goal / Epic progress*\n"
                    "Track sprint progress against Azure DevOps Epics:\n"
                    f"• `{mention} goal progress` — all projects, current sprint\n"
                    f"• `{mention} goal progress Oxiom` — filter by project\n"
                    f"• `{mention} sprint status` or `{mention} epic status`\n"
                    "Shows completion %, remaining items, and linked merged PRs per Epic.\n"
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
                    "*:satellite_antenna: Web Monitors*\n"
                    "Monitor competitors, news, and web pages for changes:\n"
                    f"• `{mention} monitor add <url> [keywords] [every 6h]` — auto-detects RSS feeds\n"
                    f"• `{mention} monitor add search <keywords> [every 6h]` — Google News search\n"
                    f"• `{mention} monitor list` / `{mention} monitor check`\n"
                    f"• `{mention} monitor pause/resume/remove <name>`\n"
                    f"• `{mention} monitor channel #news` — set where interesting items are posted\n"
                    f"• `{mention} monitor threshold 0.8` — set posting score cutoff (default 0.7)\n"
                    f"• `{mention} monitor context <description>` — set team/industry context for scoring\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*:clock1: Scheduled Tasks*\n"
                    "Automate recurring checks with alerts:\n"
                    f"• `{mention} task add db every 6h: check if device count is stable -> #monitoring`\n"
                    f"• `{mention} task add web https://site.com every 1h: alert if temp > 35C -> #alerts`\n"
                    f"• `{mention} task add kb weekdays 08:00: new security learnings since yesterday?`\n"
                    f"• `{mention} task list` / `{mention} task check <name>`\n"
                    f"• `{mention} task pause/resume/remove <name>`\n"
                    f"• `{mention} task history <name>` — last 10 runs\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*:page_facing_up: Document Publishing*\n"
                    f"Publish knowledge as structured documents to SharePoint:\n"
                    f"• `{mention} doc publish Acme Corp` — generate and upload a document\n"
                    f"• `{mention} doc publish OTA updates to IoT/Docs` — specify folder\n"
                    f"• `{mention} doc list` — list all published documents\n"
                    f"• `{mention} doc refresh Acme Corp` — force re-generate\n"
                    f"• `{mention} doc auto Acme Corp every 24h` — enable auto-refresh\n"
                    f"• `{mention} doc remove Acme Corp` — stop tracking\n"
                    "Human edits on SharePoint are ingested back into the knowledge base.\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    f"*:robot_face: Coding Tasks (Claude Code)*\n"
                    f"Pick up Azure DevOps work items and auto-implement with Claude Code:\n"
                    f"• `{mention} code add Oxiom/myRepo tag:autocode every 6h -> #dev`\n"
                    f"• `{mention} code add Oxiom tag:autocode every 6h` — auto-detect repo from work item\n"
                    f"• `{mention} code list` / `{mention} code run <name>` / `{mention} code run <name> #12345`\n"
                    f"• `{mention} code run <name> #12345 --interactive` — conversational mode via Slack thread\n"
                    f"• `{mention} code sessions` — list active interactive sessions\n"
                    f"• `{mention} code cancel <name>` — cancel an interactive session\n"
                    f"• `{mention} code pause/resume/remove <name>`\n"
                    f"• `{mention} code history <name>` / `{mention} code repos [project]`\n"
                    "Creates draft PRs with work item links. Human review required before merge.\n"
                    "Interactive mode: Claude Code posts questions in a thread — reply to continue, "
                    "say \"create PR\" to finalize, or \"cancel\" to abort.\n"
                ),
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": (
                    "*:bar_chart: Stats, Export & Briefing*\n"
                    f"• `{mention} stats` — total, weekly, and your personal count\n"
                    f"• `{mention} sources` — recently synced documents (SharePoint, Wiki, etc.)\n"
                    f"• `{mention} digest` — weekly progress briefing (merged PRs + learnings + goal progress)\n"
                    f"• `{mention} digest Oxiom` — briefing for a specific project\n"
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
                    "text": (
                        "DM me for private notes only you can query (prefix with `global:` to make it public). "
                        "| In threads, I'll keep chatting without needing @mention. "
                        "| Say `help` to show this again."
                    ),
                },
            ],
        },
    ]


def action_points_blocks(
    items: list[dict], learning_id: str | None = None
) -> list[dict]:
    blocks: list[dict] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": f"Action Points ({len(items)} item{'s' if len(items) != 1 else ''})",
            },
        },
    ]

    for i, item in enumerate(items, 1):
        assignee = item.get("assignee", "unassigned")
        deadline = item.get("deadline")
        line = f"{i}. *{item['task']}*"
        if assignee and assignee != "unassigned":
            line += f" — {assignee}"
        elif assignee == "unassigned":
            line += " — _unassigned_"
        if deadline:
            line += f" (by {deadline})"
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": line},
        })

    if learning_id:
        blocks.append({"type": "divider"})
        blocks.append({
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f":brain: Meeting notes also saved as learning (`{learning_id}`)",
                },
            ],
        })

    return blocks


def db_result_blocks(answer: str, db_name: str, row_count: int) -> list[dict]:
    blocks = _split_text_blocks(answer)
    blocks.append({
        "type": "context",
        "elements": [
            {
                "type": "mrkdwn",
                "text": f":database: Source: {db_name} | {row_count} row{'s' if row_count != 1 else ''} queried",
            },
        ],
    })
    return blocks


def _split_text_blocks(text: str, max_chars: int = 2900) -> list[dict]:
    """Split long text into multiple Slack section blocks (max 3000 chars each)."""
    text = _slack_format(text)
    blocks = []
    while text:
        if len(text) <= max_chars:
            blocks.append({
                "type": "section",
                "text": {"type": "mrkdwn", "text": text},
            })
            break
        # Find a good split point (newline near the limit)
        split_at = text.rfind("\n", 0, max_chars)
        if split_at <= 0:
            split_at = max_chars
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": text[:split_at]},
        })
        text = text[split_at:].lstrip("\n")
    return blocks


def digest_blocks(digest_text: str, count: int, pr_count: int = 0) -> list[dict]:
    parts = []
    if count:
        parts.append(f"{count} learnings")
    if pr_count:
        parts.append(f"{pr_count} merged PRs")
    title = f"Weekly Progress ({', '.join(parts)})" if parts else "Weekly Progress"
    blocks = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": title},
        },
    ]
    blocks.extend(_split_text_blocks(digest_text))
    return blocks


def goal_progress_blocks(
    epics: list, summary: str | None = None
) -> list[dict]:
    """Format Epic progress data as Slack Block Kit blocks."""
    from src.knowledge.goals import EpicProgress

    title = f"Goal Progress ({len(epics)} Epic{'s' if len(epics) != 1 else ''})"
    blocks: list[dict] = [
        {"type": "header", "text": {"type": "plain_text", "text": title}},
    ]

    if summary:
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": summary},
        })
        blocks.append({"type": "divider"})

    for i, ep in enumerate(epics):
        pct = round(100 * ep.done_items / ep.total_items) if ep.total_items else 0

        if pct >= 100:
            emoji = ":white_check_mark:"
        elif pct >= 75:
            emoji = ":large_green_circle:"
        elif pct >= 50:
            emoji = ":large_blue_circle:"
        elif pct >= 25:
            emoji = ":warning:"
        else:
            emoji = ":red_circle:"

        parts = []
        if ep.in_progress_items:
            parts.append(f"{ep.in_progress_items} In Progress")
        if ep.new_items:
            parts.append(f"{ep.new_items} New")
        status_detail = f" — {', '.join(parts)}" if parts else ""

        epic_ref = f"<{ep.epic_url}|#{ep.epic_id}>" if ep.epic_url else f"#{ep.epic_id}"
        text = (
            f"{emoji} *{ep.title}* ({epic_ref})\n"
            f"Progress: {ep.done_items}/{ep.total_items} items ({pct}%){status_detail}"
        )

        if ep.linked_prs:
            text += f"\nPRs merged: {len(ep.linked_prs)}"
            for pr in ep.linked_prs[:5]:
                pr_text = f"!{pr['id']} {pr['title']}"
                if pr.get("url"):
                    pr_text = f"<{pr['url']}|!{pr['id']} {pr['title']}>"
                text += f"\n  - {pr_text} ({pr['author']})"

        if ep.remaining:
            text += "\nRemaining:"
            for item in ep.remaining[:5]:
                assignee = item.get("assignee", "unassigned")
                if assignee == "unassigned":
                    assignee = "_unassigned_"
                item_ref = f"<{item['url']}|#{item['id']}>" if item.get("url") else f"#{item['id']}"
                text += f"\n  - {item_ref} {item['title']} ({item['state']}, {assignee})"
            if len(ep.remaining) > 5:
                text += f"\n  _...and {len(ep.remaining) - 5} more_"

        blocks.extend(_split_text_blocks(text))

        if i < len(epics) - 1:
            blocks.append({"type": "divider"})

    return blocks


def monitor_news_blocks(
    title: str, url: str, summary: str, source_name: str,
    category: str, published: str = "", monitor_name: str = "",
    learning_id: str | None = None, score: float | None = None,
) -> list[dict]:
    """Format a monitor news item for posting to the news channel."""
    emoji_map = {
        "hiring": ":briefcase:",
        "product_launch": ":rocket:",
        "partnership": ":handshake:",
        "acquisition": ":bank:",
        "funding": ":moneybag:",
        "competitor_move": ":eyes:",
        "industry_news": ":newspaper:",
        "regulatory": ":scales:",
        "other": ":bulb:",
    }
    emoji = emoji_map.get(category, ":bulb:")

    blocks = [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": f"{emoji} *<{url}|{title}>*\n{summary}",
            },
        },
    ]

    # Context line: source feed, category, date, monitor name, learning ID
    context_parts = [f"Source: {source_name}"]
    if monitor_name and monitor_name != source_name:
        context_parts.append(f"Monitor: {monitor_name}")
    context_parts.append(f"Category: {category}")
    if score is not None:
        context_parts.append(f"Score: {score:.2f}")
    if published:
        context_parts.append(published)
    if learning_id:
        context_parts.append(f"KB: `{learning_id[:8]}`")

    blocks.append({
        "type": "context",
        "elements": [
            {"type": "mrkdwn", "text": " | ".join(context_parts)},
        ],
    })

    return blocks


def monitor_list_blocks(monitors) -> list[dict]:
    """Format monitor list as Block Kit blocks."""
    blocks: list[dict] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"Web Monitors ({len(monitors)})"},
        },
    ]

    for m in monitors:
        status = ":pause_button: Paused" if m.is_paused else ":large_green_circle: Active"
        url_display = m.url if len(m.url) <= 60 else m.url[:57] + "..."
        text = (
            f"*{m.name}* — {m.type} {status}\n"
            f"URL: {url_display}\n"
            f"Interval: every {m.check_interval_hours}h"
        )
        if m.keywords:
            text += f" | Keywords: {', '.join(m.keywords[:5])}"
        thresholds = []
        if getattr(m, "post_threshold", None) is not None:
            thresholds.append(f"post={m.post_threshold:.2f}")
        if getattr(m, "ingest_threshold", None) is not None:
            thresholds.append(f"ingest={m.ingest_threshold:.2f}")
        if thresholds:
            text += f"\nThresholds: {', '.join(thresholds)}"
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": text},
        })

    return blocks


def task_list_blocks(tasks) -> list[dict]:
    """Format task list as Block Kit blocks."""
    blocks: list[dict] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"Scheduled Tasks ({len(tasks)})"},
        },
    ]

    for t in tasks:
        status = ":pause_button: Paused" if t.is_paused else ":large_green_circle: Active"
        anomaly_badge = " :chart_with_upwards_trend: anomaly" if getattr(t, "anomaly", False) else ""
        text = (
            f"*{t.name}* — {t.task_type} {status}{anomaly_badge}\n"
            f"Schedule: {t.schedule_raw}\n"
            f"Instruction: _{t.instruction}_"
        )
        if t.url:
            url_display = t.url if len(t.url) <= 60 else t.url[:57] + "..."
            text += f"\nURL: {url_display}"
        if t.db_name:
            text += f"\nDatabase: {t.db_name}"
        text += f"\nChannel: <#{t.target_channel}>"
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": text},
        })

    return blocks


def coding_task_list_blocks(tasks) -> list[dict]:
    """Format coding task list as Block Kit blocks."""
    blocks: list[dict] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": f"Coding Tasks ({len(tasks)})"},
        },
    ]

    for t in tasks:
        status = ":pause_button: Paused" if t.is_paused else ":large_green_circle: Active"
        repo_display = f"{t.project}/{t.repo}" if t.repo else f"{t.project} (auto-detect)"
        text = (
            f"*{t.name}* — {status}\n"
            f"Repo: {repo_display} | Tag: {t.tag}\n"
            f"Schedule: {t.schedule_raw}\n"
            f"Channel: <#{t.target_channel}>"
        )
        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": text},
        })

    return blocks


def pr_nudge_blocks(prs: list[dict], project_display: str) -> list[dict]:
    """Format open PRs as a daily nudge message."""
    blocks: list[dict] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": f"Open PRs — {project_display} ({len(prs)})",
            },
        },
    ]

    now = datetime.now(timezone.utc)
    for pr in prs:
        pr_id = pr.get("pullRequestId", "?")
        title = pr.get("title", "Untitled")
        author = pr.get("createdBy", {}).get("displayName", "?")
        source = pr.get("sourceRefName", "").replace("refs/heads/", "")
        target = pr.get("targetRefName", "").replace("refs/heads/", "")
        reviewers = [r.get("displayName", "") for r in pr.get("reviewers", [])]
        # Build web URL from repository API URL
        # API url: https://dev.azure.com/{org}/_apis/git/repositories/{repoId}
        # Web url: https://dev.azure.com/{org}/{project}/_git/{repo}/pullrequest/{prId}
        repo = pr.get("repository", {})
        repo_api_url = repo.get("url", "")
        repo_name = repo.get("name", "")
        project_name = repo.get("project", {}).get("name", "")
        pr_link = ""
        if repo_api_url and repo_name and project_name:
            # Extract base (e.g. https://dev.azure.com/org) from API URL
            base = repo_api_url.split("/_apis/")[0]
            pr_link = f"{base}/{project_name}/_git/{repo_name}/pullrequest/{pr_id}"
        elif repo.get("webUrl"):
            pr_link = f"{repo['webUrl']}/pullrequest/{pr_id}"

        # Calculate age
        created = pr.get("creationDate", "")
        age_str = ""
        if created:
            try:
                created_dt = datetime.fromisoformat(created.replace("Z", "+00:00"))
                days = (now - created_dt).days
                if days == 0:
                    age_str = "today"
                elif days == 1:
                    age_str = "1 day"
                else:
                    age_str = f"{days} days"
            except (ValueError, TypeError):
                pass

        title_text = f"<{pr_link}|!{pr_id} {title}>" if pr_link else f"!{pr_id} {title}"
        line = f"*{title_text}*\n"
        line += f"`{source}` → `{target}` by {author}"
        if age_str:
            line += f" · {age_str} old"
        if reviewers:
            line += f"\nReviewers: {', '.join(reviewers)}"

        blocks.append({
            "type": "section",
            "text": {"type": "mrkdwn", "text": line},
        })

    return blocks
