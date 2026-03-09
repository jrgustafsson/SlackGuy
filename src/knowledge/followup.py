import json
import logging

from src.config import settings
from src.llm.client import achat
from src.llm.prompts import FOLLOW_UP_PROMPT, FOLLOW_UP_SYSTEM

logger = logging.getLogger(__name__)


async def generate_follow_up_questions(thread_content: str) -> list[str]:
    """Generate contextual follow-up questions after thread learning.

    Returns a list of 2-3 questions, or empty list on failure or when
    the thread already contains comprehensive information.
    """
    raw = await achat(
        FOLLOW_UP_PROMPT.format(thread_content=thread_content[:6000]),
        system=FOLLOW_UP_SYSTEM,
        model=settings.synthesis_model,
        max_tokens=1024,
        temperature=0.3,
        operation="followup",
    )

    # Strip markdown code fences if present
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1]
    if raw.endswith("```"):
        raw = raw.rsplit("```", 1)[0]
    raw = raw.strip()

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.debug("Failed to parse follow-up JSON: %s", raw[:200])
        return []

    if not isinstance(data, dict):
        return []

    if not data.get("has_gaps", True):
        return []

    questions = data.get("questions", [])
    if not isinstance(questions, list):
        return []

    return [q for q in questions if isinstance(q, str) and q.strip()][:3]
