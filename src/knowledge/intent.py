import logging
import re

from src.config import settings
from src.llm.client import chat


logger = logging.getLogger(__name__)

# ── Command definitions ──────────────────────────────────────────────
# Each command has: regex patterns (for fast matching) and a description
# with examples (for LLM fallback). Adding a new command here automatically
# updates both the regex matcher and the LLM intent prompt.

COMMAND_DEFINITIONS: dict[str, dict] = {
    "CREATE_DEVOPS": {
        "patterns": [
            r"^(?:create|make|add|new|open|file|log|raise)\s+(?:an?\s+)?(?:new\s+)?(task|bug|issue|user\s*story|feature)(\s+in\s+\S+)?\s*:",
        ],
        "description": "Create a work item (task, bug, etc.) in Azure DevOps",
        "examples": [
            "create task: Fix the login page",
            "create bug in Oxiom: Sensor timeout",
            "make a task: Update docs",
            "add a bug: Login broken",
            "new task in Cloo: Refactor API",
        ],
    },
    "QUERY_DB": {
        "patterns": [r"^query\s+\w+\s*:"],
        "description": "Query a specific external database by name",
        "examples": ["query crm: top 10 accounts", "query iot: devices with low battery"],
    },
    "GOAL_TRACK": {
        "patterns": [
            r"^(goal|goals|epic|epics)\s*(progress|status|tracking|report|check)\b",
            r"^how\s+are\s+we\s+tracking\s+on\s+(goals?|epics?)\b",
            r"^(sprint|iteration)\s*(progress|status|goals?)\b",
        ],
        "description": "Show sprint goal/epic progress from Azure DevOps",
        "examples": [
            "goal progress",
            "epic status",
            "sprint progress Oxiom",
            "how are we tracking on goals?",
        ],
    },
    "UPDATE": {
        "patterns": [r"^(update|edit)\s+learning\b"],
        "description": "Update an existing learning by ID",
        "examples": ['update learning abc-123 "corrected text"'],
    },
    "DELETE": {
        "patterns": [r"^delete\s+learning\b"],
        "description": "Delete a learning by ID",
        "examples": ["delete learning abc-123"],
    },
    "SEARCH": {
        "patterns": [r"^(list|search)\s+learnings?\s+about\b"],
        "description": "Search learnings by topic",
        "examples": ['list learnings about "Acme"', 'search learnings about billing'],
    },
    "LIST": {
        "patterns": [r"^list\s+(my\s+)?learnings?\b"],
        "description": "List recent or personal learnings",
        "examples": ["list my learnings", "list learnings"],
    },
    "CATCHUP": {
        "patterns": [r"^catch\s*(me\s+)?up\b"],
        "description": "Get a structured briefing on a topic",
        "examples": ["catch me up on Acme", "catch up on OTA issues"],
    },
    "MEETING_PREP": {
        "patterns": [
            r"^(prep|prepare)\s+(for\s+)?(the\s+)?(meeting|call)\s+(with|about|for)\b",
            r"^meeting\s+prep\b",
            r"^(prep|prepare)\s+meeting\b",
        ],
        "description": "Generate a meeting prep briefing for a customer or topic",
        "examples": [
            "prep meeting with Acme",
            "prepare for the call with Northwind",
            "meeting prep Oxiom",
        ],
    },
    "EXPORT": {
        "patterns": [r"^export\b"],
        "description": "Export all learnings as JSON",
        "examples": ["export"],
    },
    "REMIND": {
        "patterns": [
            r"^remind\s+(?:me|here|channel|us|everyone)\b",
            r"^(?:list|show|my)\s+reminders?\b",
            r"^cancel\s+reminder\b",
        ],
        "description": "Set, list, or cancel reminders (one-time or recurring, DM or channel)",
        "examples": [
            "remind me in 2 hours about the meeting",
            "remind me tomorrow to follow up",
            "remind me the 12th every month to send invoices",
            "remind me every Monday about the standup",
            "remind here every Monday about the standup",
            "remind channel the 1st every month about the report",
            "remind everyone daily at 9 to check the dashboard",
            "list reminders",
            "cancel reminder abc123",
        ],
    },
    "ACTION_POINTS": {
        "patterns": [
            r"^(create\s+)?action\s*(?:points?|items?)\b",
            r"^(extract|get|find|list|create)\s+action\s*(?:points?|items?)\b",
            r"^(extract|get|find|list|create)\s+actions?\b",
            r"^actions\b",
            r"^meeting\s+actions?\b",
        ],
        "description": "Extract action items from a thread or text",
        "examples": ["action points", "actions", "create action points", "extract actions"],
    },
    "LEARN_THREAD": {
        "patterns": [r"^(learn|save|ingest)\s+(from\s+)?(this\s+)?thread\b"],
        "description": "Ingest all messages from the current thread as a learning",
        "examples": ["learn this thread", "save this thread"],
    },
    "LEARN_URL": {
        "patterns": [r"^(learn|save|ingest|read)\s+(from\s+)?<?https?://"],
        "description": "Fetch and learn content from a URL (web page, SharePoint, or DevOps)",
        "examples": [
            "learn from https://example.com/doc",
            "read https://dev.azure.com/org/project/_wiki/...",
        ],
    },
    "LISTEN": {
        "patterns": [
            r"^listen\s+here\b",
            r"^listen\s+(to\s+)?(this\s+)?channel\b",
            r"^start\s+listening\b",
            r"^listen$",
        ],
        "description": "Enable passive listening in this channel",
        "examples": ["listen here", "listen", "start listening", "listen to this channel"],
    },
    "STOP_LISTEN": {
        "patterns": [r"^stop\s+listening\b"],
        "description": "Disable passive listening in this channel",
        "examples": ["stop listening"],
    },
    "HELP": {
        "patterns": [r"^help$"],
        "description": "Show help and available commands",
        "examples": ["help"],
    },
    "STATS": {
        "patterns": [r"^(stats|status|statistics|how many learnings)\b"],
        "description": "Show knowledge base statistics",
        "examples": ["stats", "how many learnings do we have?"],
    },
    "SOURCES": {
        "patterns": [
            r"^(sources|synced\s+(files|documents|docs)|recent\s+(sources|documents|docs|files))\b",
        ],
        "description": "Show recently synced document sources",
        "examples": ["sources", "synced documents", "recent files"],
    },
    "DIGEST": {
        "patterns": [
            r"^(digest|weekly\s+(briefing|digest|summary|report)|briefing)\b",
        ],
        "description": "Generate or show the weekly progress briefing",
        "examples": ["digest", "weekly briefing", "digest Oxiom"],
    },
    "PR_STATUS": {
        "patterns": [
            r"^(?:show\s+|list\s+|get\s+|check\s+)?(?:open\s+|pending\s+|active\s+)?prs?\b",
            r"^(?:show\s+|list\s+|get\s+|check\s+)?pr\s+(?:status|nudge|review)\b",
            r"^(?:show\s+|list\s+|get\s+|check\s+)?(?:pull\s+requests?|prs?)\s+(?:to\s+review|for\s+review|in\s+)\b",
        ],
        "description": "Show open pull requests across projects (like a PR nudge)",
        "examples": [
            "open prs", "pr status", "show open prs in Oxiom",
            "prs to review", "show prs", "check prs in Cloo",
        ],
    },
    "MONITOR": {
        "patterns": [
            r"^monit(?:or|ors|oring)\s+(add|remove|delete|list|check|pause|resume|channel|status|interval|context|threshold)\b",
            r"^monit(?:or|ors|oring)\s*$",
        ],
        "description": "Manage web monitors (add/remove URLs, news searches, web pages)",
        "examples": [
            "monitor add https://example.com/news/",
            "monitor list",
            "monitor remove acme-news",
        ],
    },
    "SCHEDULED_TASK": {
        "patterns": [
            r"^tasks?\s+(add|remove|delete|list|check|pause|resume|history|update|status)\b",
            r"^tasks?\s*$",
        ],
        "description": "Manage scheduled automated tasks (add/remove/list/check/pause/resume/update)",
        "examples": [
            "task add db every 6h: check device count",
            "task list",
            "task check my-task",
            "task remove my-task",
        ],
    },
    "PUBLISH_DOC": {
        "patterns": [
            r"^doc(?:ument)?\s+(publish|generate|create|refresh|update|list|remove|delete|auto)\b",
            r"^publish\s+doc(?:ument)?\b",
        ],
        "description": "Publish or manage knowledge documents on SharePoint",
        "examples": [
            "doc publish Acme Corp",
            "doc publish OTA updates to IoT/Docs",
            "doc list",
            "doc refresh Acme Corp",
            "doc auto Acme every 12h",
        ],
    },
    "CODING_TASK": {
        "patterns": [
            r"^code\s+(add|remove|delete|list|run|pause|resume|history|repos?|status|sessions?|cancel)\b",
            r"^code\s*$",
        ],
        "description": "Manage coding tasks (pick up DevOps work items, run Claude Code, create PRs, interactive sessions)",
        "examples": [
            "code add Oxiom/myRepo tag:autocode every 6h",
            "code list",
            "code run my-task",
            "code run my-task #12345 --interactive",
            "code sessions",
            "code cancel my-task",
            "code repos",
        ],
    },
}

# Build flat pattern list for regex matching (order preserved by dict insertion order)
COMMAND_PATTERNS = [
    (pattern, cmd)
    for cmd, defn in COMMAND_DEFINITIONS.items()
    for pattern in defn["patterns"]
]


def _build_intent_system_prompt() -> str:
    """Build the LLM intent classification prompt from COMMAND_DEFINITIONS."""
    lines = [
        "You classify Slack messages sent to a knowledge bot.",
        "Respond with EXACTLY one label from the list below.",
        "",
        "Commands:",
    ]
    for cmd, defn in COMMAND_DEFINITIONS.items():
        examples = ", ".join(f'"{e}"' for e in defn["examples"][:2])
        lines.append(f"  {cmd}: {defn['description']}. E.g. {examples}")

    lines.extend([
        "",
        "Other intents:",
        "  QUESTION: The user wants to retrieve or look up information.",
        '    E.g. "What do we know about Acme?", "Tell me about the billing setup"',
        "  LEARNING: The user is sharing a new fact for the bot to store.",
        '    E.g. "Acme prefers quarterly billing", "Sensor GW-04 was replaced"',
        "  GREETING: A casual greeting (hi, hello, hey).",
        "  THANKS: A thank-you message.",
        "",
        "Rules:",
        "- If the message clearly matches a command, return that command label.",
        "- If the message is a question or information request, return QUESTION.",
        "- If the message states a fact to remember, return LEARNING.",
        "- If unsure between QUESTION and LEARNING, prefer QUESTION.",
    ])
    return "\n".join(lines)


INTENT_SYSTEM = _build_intent_system_prompt()
INTENT_PROMPT = "Classify this message:\n\n{message}"

# Quick patterns that skip the LLM entirely
GREETING_RE = re.compile(
    r"^(hi|hello|hey|yo|sup|hej|hejsan|good\s+(morning|afternoon|evening))[\s!.,]*$",
    re.IGNORECASE,
)
THANKS_RE = re.compile(
    r"^(thanks?|thank\s+you|tack|cheers|thx|ty)[\s!.,]*$",
    re.IGNORECASE,
)
# Patterns that are clearly questions / retrieval requests (skip LLM)
QUESTION_RE = re.compile(
    r"^("
    r"(what|who|where|when|why|how|which|is|are|do|does|did|can|could|will|would|should|has|have)\s+"
    r"|tell\s+me\s+(about|more)\s+"
    r"|show\s+(me\s+)?"
    r"|describe\s+"
    r"|explain\s+"
    r"|any\s+(info|information|details|knowledge)\s+(on|about)\s+"
    r"|what('s|s|\s+is)\s+"
    r"|summarize\s+"
    r"|summary\s+of\s+"
    r"|(kb|knowledge)\s*:\s*"
    r")",
    re.IGNORECASE,
)
# Also treat messages ending with ? as questions
QUESTION_MARK_RE = re.compile(r"\?\s*$")

# Detect a learning wrapped in a meta-instruction like:
#   "Acme uses quarterly billing, can you save that?"
#   "The deploy runs at 3am. Please remember this."
#   "GW-04 firmware is 2.1 — add this to the knowledge base"
# These should be treated as LEARNINGs, not QUESTIONs.
LEARNING_META_RE = re.compile(
    r"[,.\-—;]\s*"
    r"(?:can you |could you |please )?"
    r"(?:save|store|remember|record|add|log|note|learn|keep|ingest)"
    r"\s+(?:this|that|it)"
    r"(?:\s+(?:info|information|fact|detail|data|insight))?"
    r"(?:\s+(?:to |in |into )?(?:the )?"
    r"(?:knowledge\s*(?:base|graph|db)|kb|database|db|learnings?))?"
    r"(?:\s+please)?"
    r"[.!?\s]*$",
    re.IGNORECASE,
)

# Keywords that suggest the message could be a command, not a pure question.
# When these appear in a message that also matches QUESTION_RE, we skip the
# question shortcut and let the LLM classify it properly.
_COMMAND_KEYWORD_RE = re.compile(
    r"\b("
    r"goal|goals|epic|epics|sprint\s+(progress|status|goals?)"
    r"|digest|briefing|weekly\s+(summary|briefing|digest)"
    r"|action\s*(?:points?|items?)|actions\b|extract\s+actions?"
    r"|catch\s*(me\s+)?up"
    r"|listen(\s+here|\s+(to\s+)?(this\s+)?channel)?|start\s+listening|stop\s+listening"
    r"|remind\s+(?:me|here|channel|us|everyone)"
    r"|(?:list|show|my)\s+reminders?"
    r"|cancel\s+reminder"
    r"|learn\s+(from\s+)?(this\s+)?thread"
    r"|(learn|save|ingest|read)\s+(from\s+)?https?://"
    r"|export"
    r"|(?:create|make|add|new|open|file|log|raise)\s+(?:an?\s+)?(?:new\s+)?(?:task|bug|issue|user\s*story|feature)"
    r"|monit(?:or|ors|oring)\b"
    r"|tasks?\s+(add|remove|delete|list|check|pause|resume|history|update|status)\b"
    r"|code\s+(add|remove|delete|list|run|pause|resume|history|repos?|status|sessions?|cancel)\b"
    r"|doc(?:ument)?\s+(publish|generate|create|refresh|update|list|remove|delete|auto)\b"
    r"|(?:prep(?:are)?|meeting\s+prep)\s+(?:for\s+)?(?:the\s+)?(?:meeting|call)?"
    r")\b",
    re.IGNORECASE,
)


def _looks_like_command(text: str) -> bool:
    """Check if a message contains keywords suggesting it's a command, not a question."""
    return bool(_COMMAND_KEYWORD_RE.search(text))


def strip_learning_meta(message: str) -> str:
    """Remove trailing meta-instruction from a learning message."""
    return LEARNING_META_RE.sub("", message).strip()


def classify_intent(message: str) -> str:
    cleaned = message.strip().lower()

    # Quick non-LLM classifications
    if GREETING_RE.match(cleaned):
        return "GREETING"
    if THANKS_RE.match(cleaned):
        return "THANKS"

    for pattern, cmd in COMMAND_PATTERNS:
        if re.match(pattern, cleaned):
            logger.info("Intent: COMMAND:%s (regex match: %s) for: %s", cmd, pattern, cleaned[:80])
            return f"COMMAND:{cmd}"

    # Detect learnings wrapped in meta-instructions before question detection,
    # so "Acme uses billing X, can you save that?" becomes LEARNING not QUESTION.
    if LEARNING_META_RE.search(cleaned):
        logger.info("Intent: LEARNING (meta-instruction detected) for: %s", cleaned[:80])
        return "LEARNING"

    # Fast question detection — avoids LLM call for obvious retrieval requests.
    # Skip if the message looks like it could be a command (let the LLM decide).
    if QUESTION_RE.match(cleaned) or QUESTION_MARK_RE.search(cleaned):
        if not _looks_like_command(cleaned):
            logger.info("Intent: QUESTION (regex shortcut) for: %s", cleaned[:80])
            return "QUESTION"

    # Long descriptive text without question indicators is almost certainly a learning.
    # DB queries and questions are short; documentation/facts/notes are long.
    if (
        len(cleaned) > 200
        and not QUESTION_MARK_RE.search(cleaned)
        and not QUESTION_RE.match(cleaned)
    ):
        logger.info("Intent: LEARNING (long text, no question markers, %d chars) for: %s", len(cleaned), cleaned[:80])
        return "LEARNING"

    result = chat(
        INTENT_PROMPT.format(message=message),
        system=INTENT_SYSTEM,
        model=settings.intent_model,
        max_tokens=20,
        temperature=0.0,
        stop_sequences=["\n"],
        operation="intent",
    ).strip().upper()

    logger.info("Intent LLM raw=%r for: %s", result, cleaned[:80])

    # Check if the LLM returned a known command label
    for cmd in COMMAND_DEFINITIONS:
        if cmd in result:
            logger.info("Intent: COMMAND:%s (LLM) for: %s", cmd, cleaned[:80])
            return f"COMMAND:{cmd}"

    if "GREETING" in result:
        return "GREETING"
    if "THANKS" in result:
        return "THANKS"
    if "QUESTION" in result:
        return "QUESTION"
    if "LEARNING" in result or result.startswith("LEAR"):
        return "LEARNING"

    # Default: if the LLM returned empty or unrecognized, prefer QUESTION
    logger.info("Intent: QUESTION (LLM fallback, raw=%r) for: %s", result, cleaned[:80])
    return "QUESTION"
