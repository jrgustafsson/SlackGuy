"""Claude generates SQL from natural language question + schema context."""

import logging
from datetime import date

from src.config import settings
from src.llm.client import achat
from src.llm.prompts import SQL_GENERATION_SYSTEM, SQL_GENERATION_PROMPT

logger = logging.getLogger(__name__)


async def generate_sql(
    question: str,
    schema_ddl: str,
    db_description: str,
) -> str | None:
    prompt = SQL_GENERATION_PROMPT.format(
        schema=schema_ddl,
        db_description=db_description,
        question=question,
        today=date.today().isoformat(),
    )

    response = await achat(
        prompt,
        system=SQL_GENERATION_SYSTEM,
        model=settings.sql_model,
        max_tokens=1000,
        temperature=0.0,
        operation="sql_gen",
    )

    sql = _extract_sql(response)
    if not sql:
        logger.warning("Could not extract SQL from LLM response: %s", response[:200])
        return None

    return sql


async def generate_sql_retry(
    question: str,
    schema_ddl: str,
    db_description: str,
    previous_sql: str,
    error_message: str,
) -> str | None:
    prompt = SQL_GENERATION_PROMPT.format(
        schema=schema_ddl,
        db_description=db_description,
        question=question,
        today=date.today().isoformat(),
    )
    prompt += (
        f"\n\nPrevious attempt failed.\n"
        f"SQL: {previous_sql}\n"
        f"Error: {error_message}\n"
        f"Please fix the query."
    )

    response = await achat(
        prompt,
        system=SQL_GENERATION_SYSTEM,
        model=settings.sql_model,
        max_tokens=1000,
        temperature=0.0,
        operation="sql_gen",
    )

    return _extract_sql(response)


def _extract_sql(response: str) -> str | None:
    response = response.strip()

    # Try to extract from ```sql ... ``` block
    if "```" in response:
        parts = response.split("```")
        for i, part in enumerate(parts):
            if i % 2 == 1:  # Inside code block
                sql = part.strip()
                if sql.lower().startswith("sql"):
                    sql = sql[3:].strip()
                return sql

    # If response looks like raw SQL
    stripped = response.strip()
    if stripped.upper().startswith("SELECT"):
        return stripped

    return None
