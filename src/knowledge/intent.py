import logging
import re

from src.config import settings
from src.llm.client import chat
from src.llm.prompts import INTENT_PROMPT, INTENT_SYSTEM

logger = logging.getLogger(__name__)

COMMAND_PATTERNS = [
    (r"^(update|edit)\s+learning\b", "UPDATE"),
    (r"^delete\s+learning\b", "DELETE"),
    (r"^(list|search)\s+learnings?\s+about\b", "SEARCH"),
    (r"^list\s+(my\s+)?learnings?\b", "LIST"),
    (r"^catch\s*(me\s+)?up\b", "CATCHUP"),
    (r"^export\b", "EXPORT"),
    (r"^help\b", "HELP"),
]


def classify_intent(message: str) -> str:
    cleaned = message.strip().lower()

    for pattern, cmd in COMMAND_PATTERNS:
        if re.match(pattern, cleaned):
            return f"COMMAND:{cmd}"

    result = chat(
        INTENT_PROMPT.format(message=message),
        system=INTENT_SYSTEM,
        model=settings.intent_model,
        max_tokens=10,
        temperature=0.0,
    ).strip().upper()

    # Exact match
    if result in ("LEARNING", "QUESTION", "COMMAND"):
        return result

    # Fuzzy match: check if a valid intent appears in the response
    for intent in ("QUESTION", "COMMAND", "LEARNING"):
        if intent in result:
            logger.info("Fuzzy-matched intent %s from: %s", intent, result)
            return intent

    logger.warning("Unexpected intent classification: %s — defaulting to LEARNING", result)
    return "LEARNING"
