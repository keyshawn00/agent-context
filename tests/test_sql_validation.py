import pytest

sqlglot = pytest.importorskip("sqlglot")
from agent_context.integrations.sql_validation import validate_read_query


@pytest.mark.parametrize("sql", [
    "SELECT id FROM users -- DELETE old rows later",
    "/* TODO INSERT audit */ SELECT 1",
    "SELECT id FROM users WHERE msg LIKE '%UPDATE%'",
    "SELECT id FROM users WHERE name = 'a;b'",
])
def test_comments_and_string_literals_do_not_trigger_write_guards(sql):
    valid, error = validate_read_query(sql)
    assert valid, error


def test_schema_aware_cte_is_structurally_allowed_when_scope_resolution_is_unsupported():
    valid, error = validate_read_query(
        "WITH recent AS (SELECT id FROM users) SELECT id FROM recent",
        schema={"users": {"id": "INTEGER"}},
    )
    assert valid, error


def test_select_into_is_rejected():
    valid, error = validate_read_query("SELECT id INTO OUTFILE '/tmp/export.csv' FROM users")
    assert not valid
    assert "INTO" in error
