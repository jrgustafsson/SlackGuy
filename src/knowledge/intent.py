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
    (r"^(learn|save|add|ingest)\s+(this\s+)?thread\b", "LEARN_THREAD"),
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

    # LLM should only return LEARNING or QUESTION; commands are regex-only
    if result == "QUESTION" or "QUESTION" in result:
        return "QUESTION"

    return "LEARNING"
