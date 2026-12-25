"""Read-only SQL validation with optional schema-aware column checks.

The SQL parser is SQLGlot (provided by the ``integrations`` extra). This module
is a guardrail for Text2SQL workflows, not a substitute for database-level
read-only credentials, statement timeouts, or authorization.
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

try:
    import sqlglot
    from sqlglot import exp
except ImportError:  # optional dependency; basic safety checks remain available
    sqlglot = None
    exp = None


_FORBIDDEN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|ATTACH|DETACH|PRAGMA|REPLACE|VACUUM)\b",
    flags=re.IGNORECASE,
)


def _mask_sql_literals_and_comments(sql: str) -> str:
    """Replace quoted literals and SQL comments with spaces for parser fallback.

    This is intentionally a conservative lexical pass used only when SQLGlot is
    unavailable. The full validation path relies on SQLGlot's parsed AST.
    """
    out = list(sql)
    i, n = 0, len(sql)
    while i < n:
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            j = n if j < 0 else j
            for k in range(i, j):
                out[k] = " "
            i = j
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            j = n - 2 if j < 0 else j
            for k in range(i, min(j + 2, n)):
                out[k] = " "
            i = min(j + 2, n)
        elif sql[i] in "'\"`":
            quote = sql[i]
            j = i + 1
            while j < n:
                if sql[j] == quote:
                    if j + 1 < n and sql[j + 1] == quote:
                        j += 2
                        continue
                    j += 1
                    break
                if sql[j] == "\\" and j + 1 < n:
                    j += 2
                else:
                    j += 1
            for k in range(i, j):
                out[k] = " "
            i = j
        else:
            i += 1
    return "".join(out)


def _schema_to_mapping(schema: str | Mapping[str, Any]) -> dict[str, dict[str, str]]:
    """Convert ``table(col TYPE, ...)`` / CREATE TABLE snippets to SQLGlot schema."""
    if isinstance(schema, Mapping):
        result: dict[str, dict[str, str]] = {}
        for table, columns in schema.items():
            if isinstance(columns, Mapping):
                result[str(table).lower()] = {str(c).lower(): str(t) for c, t in columns.items()}
            else:
                result[str(table).lower()] = {str(c).lower(): "UNKNOWN" for c in columns}
        return result

    result: dict[str, dict[str, str]] = {}
    # This parses the schema-provider's compact metadata notation, not SQL.
    # SQL itself is parsed structurally by SQLGlot below.
    pattern = re.compile(r"([\w.]+)\s*\(([^()]*)\)")
    for match in pattern.finditer(schema):
        table = match.group(1).split(".")[-1].strip('`"[]').lower()
        columns: dict[str, str] = {}
        for item in match.group(2).split(","):
            parts = item.strip().split()
            if parts:
                columns[parts[0].strip('`"[]').lower()] = parts[1] if len(parts) > 1 else "UNKNOWN"
        if columns:
            result[table] = columns
    return result


def _validate_columns(expression: Any, schema: dict[str, dict[str, str]]) -> str | None:
    if not schema:
        return "The supplied schema contains no usable table/column definitions"

    cte_names = {
        cte.alias_or_name.lower()
        for cte in expression.find_all(exp.CTE)
        if cte.alias_or_name
    }
    table_aliases: dict[str, str] = {}
    physical_tables: list[str] = []
    for table in expression.find_all(exp.Table):
        table_name = table.name.lower()
        if table_name in cte_names:
            continue
        if table_name not in schema:
            return f"Table '{table.name}' is not present in the supplied schema"
        alias = (table.alias or table.name).lower()
        table_aliases[alias] = table_name
        if table_name not in physical_tables:
            physical_tables.append(table_name)

    # SELECT aliases are valid references in ORDER BY / GROUP BY dialects.
    select_aliases = {
        item.alias.lower()
        for item in expression.find_all(exp.Alias)
        if item.alias
    }

    for column in expression.find_all(exp.Column):
        if column.is_star:
            continue
        name = column.name.lower()
        if name in select_aliases:
            continue
        qualifier = (column.table or "").lower()
        if qualifier:
            table_name = table_aliases.get(qualifier)
            if table_name is None:
                # A qualifier not found among physical table aliases may be a
                # CTE/subquery alias. Avoid pretending we can resolve its scope.
                if qualifier in cte_names:
                    continue
                return f"Column '{column.sql()}' refers to an unknown table alias"
            if name not in schema[table_name]:
                return f"Column '{column.sql()}' does not exist in table '{table_name}'"
        elif physical_tables:
            matches = [t for t in physical_tables if name in schema[t]]
            if not matches:
                return f"Column '{name}' does not exist in the referenced tables"
            if len(matches) > 1:
                return f"Column '{name}' is ambiguous across referenced tables"
    return None


def validate_read_query(
    sql: str,
    schema: str | Mapping[str, Any] | None = None,
) -> tuple[bool, str | None]:
    """Allow one read-only SELECT/WITH statement and optionally check columns.

    SQLGlot is authoritative when installed: statement count, statement type,
    prohibited operations and SELECT INTO are checked against the parsed AST,
    so keywords/semicolons inside comments and string literals are harmless.
    Schema-aware column checks currently cover simple SELECT scopes; CTEs and
    nested SELECTs receive structural/read-only validation but skip column
    resolution until full scope-aware analysis is available.
    """
    if not isinstance(sql, str) or not sql.strip():
        return False, "SQL is empty"

    if sqlglot is None:
        masked = _mask_sql_literals_and_comments(sql).strip()
        statements = [part for part in masked.split(";") if part.strip()]
        if len(statements) != 1:
            return False, "Only one SQL statement is allowed"
        statement = statements[0].strip()
        if not re.match(r"^(SELECT|WITH)\b", statement, flags=re.IGNORECASE):
            return False, "Only SELECT or WITH queries are allowed"
        if _FORBIDDEN.search(statement) or re.search(r"\bINTO\b", statement, re.I):
            return False, "The query contains a prohibited SQL operation"
        if schema is not None:
            return False, "Schema-aware validation requires the optional 'sqlglot' dependency"
        return True, None

    try:
        parsed = sqlglot.parse(sql)
    except sqlglot.errors.ParseError as exc:
        return False, f"SQL parse error: {exc}"
    parsed = [item for item in parsed if item is not None]
    if len(parsed) != 1:
        return False, "Only one SQL statement is allowed"
    expression = parsed[0]
    if not isinstance(expression, exp.Select):
        return False, "Only SELECT or WITH queries are allowed"

    # SELECT INTO can write files/tables in some dialects; reject explicitly.
    into_type = getattr(exp, "Into", None)
    if into_type is not None and expression.find(into_type):
        return False, "SELECT INTO is not allowed"

    forbidden_types = tuple(
        cls for cls in (
            getattr(exp, name, None)
            for name in ("Insert", "Update", "Delete", "Create", "Drop", "Alter", "Command")
        ) if isinstance(cls, type)
    )
    if forbidden_types and any(expression.find(cls) for cls in forbidden_types):
        return False, "The query contains a prohibited SQL operation"

    if schema is not None:
        has_complex_scope = bool(expression.find(exp.CTE)) or len(list(expression.find_all(exp.Select))) > 1
        if not has_complex_scope:
            schema_error = _validate_columns(expression, _schema_to_mapping(schema))
            if schema_error:
                return False, schema_error
    return True, None


__all__ = ["validate_read_query"]
