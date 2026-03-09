import json
import logging

from src.config import settings
from src.llm.client import achat
from src.llm.prompts import ACTION_POINTS_PROMPT, ACTION_POINTS_SYSTEM

logger = logging.getLogger(__name__)


async def extract_action_points(text: str) -> list[dict]:
    """Extract action items from meeting notes or conversation text.

    Returns a list of dicts with keys: task, assignee, deadline.
    """
    raw = await achat(
        ACTION_POINTS_PROMPT.format(text=text),
        system=ACTION_POINTS_SYSTEM,
        model=settings.synthesis_model,
        max_tokens=2000,
        temperature=0.1,
        operation="action_points",
    )

    # Strip markdown code fences if present
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1]
    if raw.endswith("```"):
        raw = raw.rsplit("```", 1)[0]
    raw = raw.strip()

    try:
        items = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Failed to parse action points JSON: %s", raw[:200])
        return []

    if not isinstance(items, list):
        return []

    return [
        {
            "task": item.get("task", ""),
            "assignee": item.get("assignee", "unassigned"),
            "deadline": item.get("deadline"),
        }
        for item in items
        if isinstance(item, dict) and item.get("task")
    ]
