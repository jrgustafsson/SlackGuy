"""Shared parsing utilities for LLM output."""

import json


def extract_json(raw: str) -> dict | None:
    """Try to extract JSON from LLM output.

    Handles: raw JSON, markdown-fenced JSON, JSON embedded in text,
    and truncated JSON with missing closing braces/quotes.
    """
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    start = raw.find("{")
    if start < 0:
        return None
    fragment = raw[start:]
    try:
        return json.loads(fragment)
    except json.JSONDecodeError:
        pass
    # Attempt repair of truncated JSON
    repaired = fragment.rstrip()
    if repaired.count('"') % 2 == 1:
        repaired += '"'
    if not repaired.endswith("}"):
        repaired += "}"
    try:
        return json.loads(repaired)
    except json.JSONDecodeError:
        return None
