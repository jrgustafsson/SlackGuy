"""Schema discovery from information_schema, caching, and LLM formatting."""

import logging
import re
import time

from sqlalchemy import text

from src.external_db.config import ExternalDbConfig
from src.external_db.connections import get_engine

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 6 * 3600  # 6 hours
MAX_SCHEMA_CHARS = 8000

# Columns excluded from schema discovery to prevent leaking sensitive data
SENSITIVE_COLUMN_RE = re.compile(
    r"password|passwd|pass_hash|secret|api_key|apikey|access_token|refresh_token"
    r"|salt|ssn|social_security|credit_card|card_number|cvv|pin|private_key",
    re.IGNORECASE,
)

_cache: dict[str, tuple[float, str]] = {}


async def get_schema(config: ExternalDbConfig) -> str:
    cached = _cache.get(config.name)
    if cached and (time.monotonic() - cached[0]) < CACHE_TTL_SECONDS:
        return cached[1]

    ddl = await _discover_schema(config)
    _cache[config.name] = (time.monotonic(), ddl)
    return ddl


async def _discover_schema(config: ExternalDbConfig) -> str:
    engine = get_engine(config.name)
    if not engine:
        return ""

    schemas_filter = ", ".join(f"'{s}'" for s in config.schemas)

    columns_sql = text(f"""
        SELECT table_schema, table_name, column_name, data_type, is_nullable
        FROM information_schema.columns
        WHERE table_schema IN ({schemas_filter})
        ORDER BY table_schema, table_name, ordinal_position
    """)

    fk_sql = text(f"""
        SELECT
            tc.table_schema, tc.table_name, kcu.column_name,
            ccu.table_schema AS ref_schema, ccu.table_name AS ref_table,
            ccu.column_name AS ref_column
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
            ON tc.constraint_name = kcu.constraint_name
            AND tc.table_schema = kcu.table_schema
        JOIN information_schema.constraint_column_usage ccu
            ON tc.constraint_name = ccu.constraint_name
            AND tc.table_schema = ccu.table_schema
        WHERE tc.constraint_type = 'FOREIGN KEY'
            AND tc.table_schema IN ({schemas_filter})
    """)

    try:
        async with engine.connect() as conn:
            col_result = await conn.execute(columns_sql)
            columns = col_result.fetchall()
            fk_result = await conn.execute(fk_sql)
            fks = fk_result.fetchall()
    except Exception:
        logger.exception("Failed to discover schema for %s", config.name)
        return ""

    return _format_ddl(columns, fks, config)


def _format_ddl(
    columns: list, fks: list, config: ExternalDbConfig
) -> str:
    # Group columns by table, filtering out excluded tables and sensitive columns
    excluded = set(config.exclude_tables)
    tables: dict[str, list] = {}
    for row in columns:
        table_name = row[1]
        if table_name in excluded:
            continue
        col_name = row[2]
        if SENSITIVE_COLUMN_RE.search(col_name):
            continue
        key = f"{row[0]}.{row[1]}"
        tables.setdefault(key, []).append(row)

    # Index FK relationships
    fk_map: dict[str, str] = {}
    for row in fks:
        fk_map[f"{row[0]}.{row[1]}.{row[2]}"] = f"{row[3]}.{row[4]}.{row[5]}"

    annotations = config.schema_annotations
    lines = [f"-- Database: {config.display_name}"]

    for table_key, cols in tables.items():
        schema_name, table_name = table_key.split(".", 1)
        table_ann = annotations.get(table_name, {})
        table_desc = table_ann.get("_description", "")

        if table_desc:
            lines.append(f"-- {table_desc}")
        lines.append(f"CREATE TABLE {table_key} (")

        col_lines = []
        for col in cols:
            col_schema, col_table, col_name, data_type, nullable = col
            quoted_name = f'"{col_name}"' if col_name != col_name.lower() else col_name
            col_def = f"  {quoted_name} {data_type}"
            if data_type in ("json", "jsonb"):
                col_def += "  -- NOT usable in GROUP BY/DISTINCT; cast to text if needed"
            if nullable == "NO":
                col_def += " NOT NULL"

            # Add FK reference
            fk_key = f"{col_schema}.{col_table}.{col_name}"
            if fk_key in fk_map:
                col_def += f" REFERENCES {fk_map[fk_key]}"

            # Add column annotation
            col_ann = table_ann.get(col_name, {})
            if isinstance(col_ann, dict):
                desc = col_ann.get("description", "")
                enum_vals = col_ann.get("enum_values", [])
                comment_parts = []
                if desc:
                    comment_parts.append(desc)
                if enum_vals:
                    comment_parts.append(f"values: {', '.join(enum_vals)}")
                if comment_parts:
                    col_def += f"  -- {'; '.join(comment_parts)}"

            col_lines.append(col_def)

        lines.append(",\n".join(col_lines))
        lines.append(");")
        lines.append("")

    result = "\n".join(lines)

    # Truncate if too long
    if len(result) > MAX_SCHEMA_CHARS:
        result = result[:MAX_SCHEMA_CHARS] + "\n-- (schema truncated)"

    return result


def clear_cache(db_name: str | None = None) -> None:
    if db_name:
        _cache.pop(db_name, None)
    else:
        _cache.clear()
