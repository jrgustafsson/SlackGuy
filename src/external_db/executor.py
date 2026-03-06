"""Execute validated SQL with timeout + row limit, format results."""

import asyncio
import logging
from dataclasses import dataclass, field

from sqlalchemy import text

from src.external_db.config import ExternalDbConfig
from src.external_db.connections import get_engine

logger = logging.getLogger(__name__)


@dataclass
class QueryResult:
    columns: list[str] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    error: str | None = None

    def format_for_llm(self, max_chars: int = 6000) -> str:
        if self.error:
            return f"Query error: {self.error}"
        if not self.rows:
            return "Query returned no results."

        lines = [" | ".join(self.columns)]
        lines.append("-" * len(lines[0]))

        total = len(lines[0]) + len(lines[1])
        for row in self.rows:
            line = " | ".join(str(v) if v is not None else "NULL" for v in row)
            total += len(line) + 1
            if total > max_chars:
                lines.append(f"... (truncated, {self.row_count} total rows)")
                break
            lines.append(line)

        if self.truncated:
            lines.append(f"(Results capped at {len(self.rows)} rows)")

        return "\n".join(lines)


async def execute_query(
    sql: str,
    config: ExternalDbConfig,
) -> QueryResult:
    engine = get_engine(config.name)
    if not engine:
        logger.warning("No engine found for DB '%s' — was it initialized?", config.name)
        return QueryResult(error=f"No connection for database '{config.name}'")

    timeout = config.query_timeout_seconds + 5  # asyncio timeout slightly longer than DB timeout

    try:
        logger.info("Executing SQL on '%s' (timeout=%ds): %s", config.name, timeout, sql[:200])
        async with asyncio.timeout(timeout):
            async with engine.connect() as conn:
                result = await conn.execute(text(sql))
                columns = list(result.keys())
                rows = [list(row) for row in result.fetchall()]

                truncated = len(rows) >= config.max_rows
                logger.info(
                    "Query on '%s' returned %d rows (truncated=%s)",
                    config.name, len(rows), truncated,
                )
                return QueryResult(
                    columns=columns,
                    rows=rows,
                    row_count=len(rows),
                    truncated=truncated,
                )
    except asyncio.TimeoutError:
        return QueryResult(
            error=f"Query timed out ({config.query_timeout_seconds}s)"
        )
    except Exception as e:
        error_msg = str(e)
        # Clean up verbose SQLAlchemy errors
        if "\n" in error_msg:
            error_msg = error_msg.split("\n")[0]
        logger.exception("Query execution failed on %s", config.name)
        return QueryResult(error=error_msg)
