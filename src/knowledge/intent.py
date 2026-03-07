import logging
import re

from src.config import settings
from src.llm.client import chat
from src.llm.prompts import INTENT_PROMPT, INTENT_SYSTEM

logger = logging.getLogger(__name__)

# Order matters: more specific patterns first
COMMAND_PATTERNS = [
    (r"^create\s+(task|bug|issue|user\s*story|feature)(\s+in\s+\S+)?\s*:", "CREATE_DEVOPS"),
    (r"^query\s+\w+\s*:", "QUERY_DB"),
    (r"^(goal|goals|epic|epics)\s*(progress|status|tracking|report|check)\b", "GOAL_TRACK"),
    (r"^how\s+are\s+we\s+tracking\s+on\s+(goals?|epics?)\b", "GOAL_TRACK"),
    (r"^(sprint|iteration)\s*(progress|status|goals?)\b", "GOAL_TRACK"),
    (r"^(update|edit)\s+learning\b", "UPDATE"),
    (r"^delete\s+learning\b", "DELETE"),
    (r"^(list|search)\s+learnings?\s+about\b", "SEARCH"),
    (r"^list\s+(my\s+)?learnings?\b", "LIST"),
    (r"^catch\s*(me\s+)?up\b", "CATCHUP"),
    (r"^export\b", "EXPORT"),
    (r"^remind\s+me\b", "REMIND"),
    (r"^(action\s*(?:points|items)|extract\s+actions?|meeting\s+actions?)\b", "ACTION_POINTS"),
    (r"^(learn|save|ingest)\s+(from\s+)?(this\s+)?thread\b", "LEARN_THREAD"),
    (r"^listen\s+here\b", "LISTEN"),
    (r"^stop\s+listening\b", "STOP_LISTEN"),
    (r"^help$", "HELP"),  # Exact match only — "help me understand X" goes to LLM
    (r"^(stats|status|statistics|how many learnings)\b", "STATS"),
    (r"^(sources|synced\s+(files|documents|docs)|recent\s+(sources|documents|docs|files))\b", "SOURCES"),
    (r"^(digest|weekly\s+(briefing|digest|summary|report)|briefing)\b", "DIGEST"),
]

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
    r"|show\s+me\s+"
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
    r"(?:\s+(?:to |in |into )?(?:the )?"
    r"(?:knowledge\s*(?:base|graph|db)|kb|database|db|learnings?))?"
    r"(?:\s+please)?"
    r"[.!?\s]*$",
    re.IGNORECASE,
)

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

    # Fast question detection — avoids LLM call for obvious retrieval requests
    if QUESTION_RE.match(cleaned) or QUESTION_MARK_RE.search(cleaned):
        logger.info("Intent: QUESTION (regex shortcut) for: %s", cleaned[:80])
        return "QUESTION"

    result = chat(
        INTENT_PROMPT.format(message=message),
        system=INTENT_SYSTEM,
        model=settings.intent_model,
        max_tokens=10,
        temperature=0.0,
        stop_sequences=[".", ",", "\n"],
    ).strip().upper()

    # LLM should only return LEARNING or QUESTION; commands are regex-only.
    # Check for QUESTION anywhere in response to handle verbose models.
    if "QUESTION" in result:
        logger.info("Intent: QUESTION (LLM raw=%r) for: %s", result, cleaned[:80])
        return "QUESTION"

    logger.info("Intent: LEARNING (LLM raw=%r) for: %s", result, cleaned[:80])
    return "LEARNING"
