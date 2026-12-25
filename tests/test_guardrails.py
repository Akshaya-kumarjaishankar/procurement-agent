"""Check that safe queries pass and unsafe ones are blocked."""

from pathlib import Path

import duckdb
import pytest

from procurement.database import QueryTimeoutError, open_database, run_query
from procurement.guardrails import UnsafeQueryError, check_sql

SAFE = [
    "SELECT count(*) FROM purchase_orders",
    "select supplier, sum(ordered_amount) from PURCHASE_ORDERS group by 1 order by 2 desc limit 5",
    "WITH t AS (SELECT department FROM purchase_orders) SELECT count(*) FROM t",
    "SELECT * FROM (SELECT supplier FROM purchase_orders) AS s",
    "SELECT supplier FROM purchase_orders UNION SELECT department FROM purchase_orders",
    "SELECT date_trunc('month', order_date) AS m, count(*) FROM purchase_orders GROUP BY m",
    "SELECT supplier FROM purchase_orders WHERE item ILIKE '%delete; drop table%'",
    "SELECT supplier FROM purchase_orders; -- one statement with a comment",
]

UNSAFE = [
    "",
    "not sql at all",
    "SELECT 1",
    "DELETE FROM purchase_orders",
    "UPDATE purchase_orders SET ordered_amount = 0",
    "INSERT INTO purchase_orders SELECT * FROM purchase_orders",
    "DROP TABLE purchase_orders",
    "CREATE TABLE copy AS SELECT * FROM purchase_orders",
    "ALTER TABLE purchase_orders ADD COLUMN x INTEGER",
    "SELECT * FROM purchase_orders; DROP TABLE purchase_orders",
    "SELECT * FROM other_table",
    "SELECT * FROM purchase_orders JOIN other_table USING (supplier)",
    "SELECT * FROM purchase_orders WHERE supplier IN (SELECT name FROM other_table)",
    "SELECT * FROM information_schema.tables",
    "SELECT * FROM duckdb_settings()",
    "SELECT * FROM sqlite_master",
    "SELECT * FROM 'data/raw/file.csv'",
    "SELECT * FROM read_csv('data/raw/file.csv')",
    "SELECT * FROM purchase_orders, read_text('.env')",
    "SELECT * FROM query('DROP TABLE purchase_orders')",
    "SELECT getenv('GROQ_API_KEY') FROM purchase_orders",
    "SELECT current_setting('memory_limit') FROM purchase_orders",
    "SELECT * FROM purchase_orders, LATERAL duckdb_settings()",
    "WITH x AS (DELETE FROM purchase_orders RETURNING *) SELECT * FROM x",
    "COPY purchase_orders TO 'out.csv'",
    "COPY (SELECT * FROM purchase_orders) TO 'out.csv'",
    "ATTACH 'other.duckdb'",
    "SET memory_limit = '10GB'",
    "PRAGMA database_list",
    "INSTALL httpfs",
    "EXPORT DATABASE 'out'",
    "CALL pragma_version()",
]


@pytest.mark.parametrize("sql", SAFE)
def test_safe_queries_pass(sql: str) -> None:
    check_sql(sql)


@pytest.mark.parametrize("sql", UNSAFE)
def test_unsafe_queries_are_blocked(sql: str) -> None:
    with pytest.raises(UnsafeQueryError):
        check_sql(sql)


@pytest.fixture
def con(tmp_path: Path):
    """A small locked database with 5,000 rows."""
    path = tmp_path / "test.duckdb"
    with duckdb.connect(str(path)) as writer:
        writer.execute(
            "CREATE TABLE purchase_orders AS "
            "SELECT 'Supplier ' || i AS supplier, i * 1.5 AS ordered_amount FROM range(5000) t(i)"
        )
    connection = open_database(path)
    yield connection
    connection.close()


def test_result_and_row_limit(con: duckdb.DuckDBPyConnection) -> None:
    result = run_query(con, "SELECT supplier FROM purchase_orders", max_rows=10)
    assert (result.columns, len(result.rows), result.truncated) == (["supplier"], 10, True)
    assert not run_query(con, "SELECT count(*) FROM purchase_orders").truncated


def test_run_query_always_checks_first(con: duckdb.DuckDBPyConnection) -> None:
    with pytest.raises(UnsafeQueryError):
        run_query(con, "DELETE FROM purchase_orders")


def test_slow_query_is_stopped_and_connection_still_works(con: duckdb.DuckDBPyConnection) -> None:
    slow = (
        "SELECT max(a.ordered_amount * b.ordered_amount * c.ordered_amount * d.ordered_amount) "
        "FROM purchase_orders a, purchase_orders b, purchase_orders c, purchase_orders d"
    )
    with pytest.raises(QueryTimeoutError):
        run_query(con, slow, timeout_seconds=0.5)
    assert run_query(con, "SELECT count(*) FROM purchase_orders").rows == [(5000,)]


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM purchase_orders",
        "CREATE TABLE x (i INTEGER)",
        "SELECT * FROM read_text('README.md')",
        "COPY purchase_orders TO 'stolen.csv'",
        "SET enable_external_access = true",
        "SET memory_limit = '10GB'",
    ],
)
def test_database_blocks_attacks_even_without_the_check(
    con: duckdb.DuckDBPyConnection, sql: str
) -> None:
    with pytest.raises(duckdb.Error):
        con.execute(sql)
