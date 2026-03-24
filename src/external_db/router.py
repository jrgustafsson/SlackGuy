"""Keyword matching to route questions to the right external database(s)."""

import logging
import re

from src.external_db.config import ExternalDbConfig

logger = logging.getLogger(__name__)

# Explicit override: "query crm: what is..." or "query iot: how many..."
EXPLICIT_RE = re.compile(r"^query\s+(\w+)\s*:\s*(.+)$", re.IGNORECASE)

# Minimum keyword score to consider a match
MIN_SCORE = 1

# Messages longer than this are almost certainly not DB queries — they're learnings,
# documentation, or long-form text that happens to contain a keyword.
MAX_QUERY_LENGTH = 300

# Questions containing these words are asking about static knowledge (documents,
# designs, wiki pages) — not live database data. Skip DB routing entirely.
KB_SKIP_KEYWORDS = re.compile(
    r"\b(?:sharepoint|wiki|devops|confluence|document|documents|documentation"
    r"|design|designs|schematic|schematics|diagram|diagrams|drawing|drawings"
    r"|specification|specifications|spec|specs|datasheet|datasheets"
    r"|manual|manuals|guide|guides|readme|changelog"
    r"|architecture|pinout|bom|bill of materials"
    r"|where.{0,20}(?:find|located|stored|saved|shared|published))\b",
    re.IGNORECASE,
)


def route_question(
    question: str,
    configs: list[ExternalDbConfig],
) -> tuple[list[ExternalDbConfig], str]:
    """Return (matching configs, cleaned question). Empty list = no match."""
    if not configs:
        logger.debug("No external DB configs available for routing")
        return [], question

    # Check explicit override first (always honoured regardless of length)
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

    # Questions about documents, designs, wikis etc. go straight to knowledge base
    if KB_SKIP_KEYWORDS.search(question):
        logger.info("External DB: skipping — question refers to static knowledge (docs/designs/wiki)")
        return [], question

    # Long messages are learnings/documentation, not DB queries
    if len(question) > MAX_QUERY_LENGTH:
        logger.info(
            "External DB: skipping — message too long (%d chars) to be a query",
            len(question),
        )
        return [], question

    # Keyword scoring — word-boundary match to avoid false positives from
    # keywords embedded in longer words or incidental mentions in long text
    question_lower = question.lower()
    scored: list[tuple[int, ExternalDbConfig]] = []

    for cfg in configs:
        matched_kws = [
            kw for kw in cfg.routing_keywords
            if re.search(r"\b" + re.escape(kw.lower()) + r"s?\b", question_lower)
        ]
        score = len(matched_kws)
        if matched_kws:
            logger.info("DB '%s' matched keywords: %s (score=%d)", cfg.name, matched_kws, score)
        if score >= MIN_SCORE:
            scored.append((score, cfg))

    if not scored:
        logger.info("No DB keyword match for question: '%s'", question[:100])

    scored.sort(key=lambda x: x[0], reverse=True)
    return [cfg for _, cfg in scored], question
