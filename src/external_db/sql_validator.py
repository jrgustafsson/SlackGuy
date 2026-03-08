"""Safety validation for generated SQL: block writes, enforce LIMIT, strip comments."""

import re

# Forbidden keywords that indicate write operations or dangerous actions
FORBIDDEN_PATTERNS = [
    r"\bINSERT\b",
    r"\bUPDATE\b",
    r"\bDELETE\b",
    r"\bDROP\b",
    r"\bALTER\b",
    r"\bTRUNCATE\b",
    r"\bCREATE\b",
    r"\bGRANT\b",
    r"\bREVOKE\b",
    r"\bEXECUTE\b",
    r"\bCALL\b",
    r"\bCOPY\b",
    r"\bIMPORT\b",
    r"\bSET\b",
    r"\bpg_sleep\b",
    r"\bpg_catalog\b",
    r"\binformation_schema\b",
    r"\bpg_",
    r"\bDBLINK\b",
    r"\bLO_IMPORT\b",
    r"\bLO_EXPORT\b",
]

FORBIDDEN_RE = re.compile("|".join(FORBIDDEN_PATTERNS), re.IGNORECASE)

# Columns that must never appear in queries (sensitive user data)
SENSITIVE_COLUMN_PATTERNS = [
    r"\bpassword\b",
    r"\bpasswd\b",
    r"\bpassword_hash\b",
    r"\bpasswordhash\b",
    r"\bhashed_password\b",
    r"\bpass_hash\b",
    r"\bsecret\b",
    r"\bapi_key\b",
    r"\bapikey\b",
    r"\baccess_token\b",
    r"\brefresh_token\b",
    r"\bsalt\b",
    r"\bssn\b",
    r"\bsocial_security\b",
    r"\bcredit_card\b",
    r"\bcard_number\b",
    r"\bcvv\b",
    r"\bpin\b",
    r"\bprivate_key\b",
]

SENSITIVE_RE = re.compile("|".join(SENSITIVE_COLUMN_PATTERNS), re.IGNORECASE)

LIMIT_RE = re.compile(r"\bLIMIT\s+(\d+)\b", re.IGNORECASE)
SELECT_RE = re.compile(r"^\s*SELECT\b", re.IGNORECASE)
COMMENT_LINE_RE = re.compile(r"--.*$", re.MULTILINE)
COMMENT_BLOCK_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
# Note: semicolon stripping is handled by _strip_trailing_statements()
# which is aware of string literals.
class SqlValidationError(Exception):
    pass


def _strip_trailing_statements(sql: str) -> str:
    """Remove everything after the first semicolon that isn't inside a string literal."""
    in_single = False
    in_double = False
    for i, ch in enumerate(sql):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == ";" and not in_single and not in_double:
            # Truncate at the first real semicolon
            return sql[:i].strip()
    return sql


def validate_and_fix(sql: str, max_rows: int = 100, exclude_tables: list[str] | None = None) -> str:
    # Strip comments first (could hide forbidden SQL)
    sql = COMMENT_LINE_RE.sub("", sql)
    sql = COMMENT_BLOCK_RE.sub("", sql)
    sql = sql.strip()

    # Remove trailing semicolons and anything after (no multi-statement),
    # but respect string literals so ';' inside quoted values is preserved.
    sql = _strip_trailing_statements(sql).strip()

    if not sql:
        raise SqlValidationError("Empty SQL query")

    # Must start with SELECT
    if not SELECT_RE.match(sql):
        raise SqlValidationError("Only SELECT queries are allowed")

    # Check for forbidden patterns
    match = FORBIDDEN_RE.search(sql)
    if match:
        raise SqlValidationError(f"Forbidden SQL keyword: {match.group()}")

    # Check for sensitive column access
    sensitive_match = SENSITIVE_RE.search(sql)
    if sensitive_match:
        raise SqlValidationError(
            f"Query references sensitive column: {sensitive_match.group()}"
        )

    # Check for excluded tables
    if exclude_tables:
        for table in exclude_tables:
            if re.search(rf"\b{re.escape(table)}\b", sql, re.IGNORECASE):
                raise SqlValidationError(f"Query references excluded table: {table}")

    # Check subquery depth (max 4)
    depth = _max_subquery_depth(sql)
    if depth > 4:
        raise SqlValidationError(f"Subquery nesting too deep ({depth} levels, max 4)")

    # Enforce LIMIT
    limit_match = LIMIT_RE.search(sql)
    if limit_match:
        current_limit = int(limit_match.group(1))
        if current_limit > max_rows:
            sql = LIMIT_RE.sub(f"LIMIT {max_rows}", sql, count=1)
    else:
        sql += f" LIMIT {max_rows}"

    return sql


def _max_subquery_depth(sql: str) -> int:
    """Count nesting depth of actual subqueries (SELECT inside parentheses).

    Only '(' immediately followed by SELECT (ignoring whitespace) counts as a
    subquery level.  Plain function-call parentheses like EXTRACT(...) and
    COALESCE(...) are ignored so they don't trigger false positives.
    """
    upper = sql.upper()
    max_depth = 0
    depth = 0
    i = 0
    while i < len(upper):
        if upper[i] == "(":
            rest = upper[i + 1:].lstrip()
            if rest.startswith("SELECT"):
                depth += 1
                max_depth = max(max_depth, depth)
        elif upper[i] == ")":
            if depth > 0:
                depth -= 1
        i += 1
    return max_depth
