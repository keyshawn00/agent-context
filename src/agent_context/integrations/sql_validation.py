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
    """Allow one SELECT/WITH statement and optionally validate referenced schema.

    Schema-aware validation checks table and column references for straightforward
    SELECT queries. Complex CTE/subquery scope resolution is intentionally
    conservative; use database-side validation and read-only credentials too.
    """
    statement = sql.strip()
    if not statement:
        return False, "SQL is empty"
    if statement.endswith(";"):
        statement = statement[:-1].rstrip()
    if ";" in statement:
        return False, "Only one SQL statement is allowed"
    if not re.match(r"^(SELECT|WITH)\b", statement, flags=re.IGNORECASE):
        return False, "Only SELECT or WITH queries are allowed"
    if _FORBIDDEN.search(statement):
        return False, "The query contains a prohibited SQL operation"

    if sqlglot is None:
        if schema is not None:
            return False, "Schema-aware validation requires the optional 'sqlglot' dependency"
        return True, None

    try:
        parsed = sqlglot.parse(statement)
    except sqlglot.errors.ParseError as exc:
        return False, f"SQL parse error: {exc}"
    if len(parsed) != 1 or parsed[0] is None:
        return False, "Only one SQL statement is allowed"
    expression = parsed[0]
    if not isinstance(expression, exp.Select):
        return False, "Only SELECT or WITH queries are allowed"

    if schema is not None:
        if expression.find(exp.CTE) or len(list(expression.find_all(exp.Select))) > 1:
            return False, "Schema-aware validation currently supports single-scope SELECT queries; CTEs and nested SELECTs are not yet validated"
        schema_error = _validate_columns(expression, _schema_to_mapping(schema))
        if schema_error:
            return False, schema_error
    return True, None


__all__ = ["validate_read_query"]
