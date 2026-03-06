"""Keyword matching to route questions to the right external database(s)."""

import logging
import re

from src.external_db.config import ExternalDbConfig

logger = logging.getLogger(__name__)

# Explicit override: "query crm: what is..." or "query iot: how many..."
EXPLICIT_RE = re.compile(r"^query\s+(\w+)\s*:\s*(.+)$", re.IGNORECASE)

# Minimum keyword score to consider a match
MIN_SCORE = 1


def route_question(
    question: str,
    configs: list[ExternalDbConfig],
) -> tuple[list[ExternalDbConfig], str]:
    """Return (matching configs, cleaned question). Empty list = no match."""
    if not configs:
        logger.debug("No external DB configs available for routing")
        return [], question

    # Check explicit override first
    match = EXPLICIT_RE.match(question.strip())
    if match:
        db_name = match.group(1).lower()
        cleaned = match.group(2).strip()
        for cfg in configs:
            if cfg.name.lower() == db_name:
                logger.info("Explicit DB override matched: %s", cfg.name)
                return [cfg], cleaned
        logger.warning("Explicit DB override '%s' not found in configs", db_name)
        return [], question

    # Keyword scoring — substring match to handle plurals/compounds
    question_lower = question.lower()
    scored: list[tuple[int, ExternalDbConfig]] = []

    for cfg in configs:
        matched_kws = [kw for kw in cfg.routing_keywords if kw.lower() in question_lower]
        score = len(matched_kws)
        if matched_kws:
            logger.info("DB '%s' matched keywords: %s (score=%d)", cfg.name, matched_kws, score)
        if score >= MIN_SCORE:
            scored.append((score, cfg))

    if not scored:
        logger.info("No DB keyword match for question: '%s'", question[:100])

    scored.sort(key=lambda x: x[0], reverse=True)
    return [cfg for _, cfg in scored], question
