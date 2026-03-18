"""Classify Claude Code output as complete, has_questions, or error."""

import json
import logging
import re
from dataclasses import dataclass, field

from src.config import settings
from src.llm.client import achat
from src.llm.prompts import CODING_CLASSIFY_SYSTEM

logger = logging.getLogger(__name__)

# Heuristic question patterns
_QUESTION_PATTERNS = [
    re.compile(r"\bshould I\b", re.IGNORECASE),
    re.compile(r"\bcould you (?:clarify|confirm|specify|tell)\b", re.IGNORECASE),
    re.compile(r"\bwhich (?:approach|option|method|way)\b", re.IGNORECASE),
    re.compile(r"\bdo you (?:want|prefer|need)\b", re.IGNORECASE),
    re.compile(r"\bwould you (?:like|prefer)\b", re.IGNORECASE),
    re.compile(r"\bplease (?:clarify|confirm|specify|let me know)\b", re.IGNORECASE),
    re.compile(r"\bI (?:need|have) (?:a |some )?(?:question|clarification)\b", re.IGNORECASE),
    re.compile(r"\bbefore I (?:proceed|continue)\b", re.IGNORECASE),
]


@dataclass
class OutputClassification:
    action: str  # "complete", "has_questions", "error"
    summary: str  # Human-readable summary
    questions: list[str] = field(default_factory=list)


def _extract_result_text(stdout: str) -> str:
    """Extract the result text from Claude Code JSON output."""
    try:
        data = json.loads(stdout)
        return data.get("result", "") or ""
    except (json.JSONDecodeError, TypeError):
        return stdout[:3000]


def _count_question_sentences(text: str) -> list[str]:
    """Extract sentences ending with ? from the text."""
    sentences = re.split(r'(?<=[.!?])\s+', text)
    return [s.strip() for s in sentences if s.strip().endswith("?")]


async def classify_output(stdout: str) -> OutputClassification:
    """Classify Claude Code output to determine next action."""
    result_text = _extract_result_text(stdout)

    if not result_text:
        return OutputClassification(
            action="error",
            summary="Claude Code produced no output.",
        )

    # Heuristic pass: check for question patterns
    question_sentences = _count_question_sentences(result_text)
    pattern_matches = sum(1 for p in _QUESTION_PATTERNS if p.search(result_text))

    # Strong heuristic signal: multiple question marks or patterns
    if len(question_sentences) >= 2 or pattern_matches >= 2:
        return OutputClassification(
            action="has_questions",
            summary="Claude Code has questions before proceeding.",
            questions=question_sentences[:5],
        )

    # Clear completion signal: no questions at all
    if len(question_sentences) == 0 and pattern_matches == 0:
        return OutputClassification(
            action="complete",
            summary=result_text[:200],
        )

    # Ambiguous — use LLM to classify
    try:
        response = await achat(
            result_text[:2000],
            system=CODING_CLASSIFY_SYSTEM,
            model=settings.scoring_model,
            max_tokens=200,
            temperature=0.0,
            operation="coding_classify",
        )
        data = json.loads(response.strip())
        action = data.get("action", "complete")
        if action not in ("complete", "has_questions"):
            action = "complete"
        return OutputClassification(
            action=action,
            summary=data.get("summary", result_text[:200]),
            questions=data.get("questions", question_sentences[:5]),
        )
    except Exception:
        logger.warning("LLM classification failed, defaulting to complete", exc_info=True)
        return OutputClassification(
            action="complete",
            summary=result_text[:200],
        )
