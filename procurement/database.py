"""Run checked queries on a locked, read-only database."""

import threading
from dataclasses import dataclass
from pathlib import Path

import duckdb

from procurement.guardrails import check_sql

MAX_ROWS = 100
TIMEOUT_SECONDS = 10.0


class QueryTimeoutError(RuntimeError):
    """The query took too long and was stopped."""


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    truncated: bool  # True when there were more rows than we return.


def open_database(path: Path) -> duckdb.DuckDBPyConnection:
    """Open the database so it cannot change data, reach files or the web, or be unlocked."""
    return duckdb.connect(
        str(path),
        read_only=True,
        config={
            "enable_external_access": "false",
            "memory_limit": "512MB",
            "threads": "2",
            "lock_configuration": "true",
        },
    )


def run_query(
    con: duckdb.DuckDBPyConnection,
    sql: str,
    max_rows: int = MAX_ROWS,
    timeout_seconds: float = TIMEOUT_SECONDS,
) -> QueryResult:
    """Check a query, run it, and return a limited number of rows."""
    check_sql(sql)
    timer = threading.Timer(timeout_seconds, con.interrupt)
    timer.start()
    try:
        cursor = con.execute(sql)
        columns = [column[0] for column in cursor.description]
        rows = cursor.fetchmany(max_rows + 1)
    except duckdb.InterruptException as error:
        raise QueryTimeoutError(f"The query took longer than {timeout_seconds} seconds.") from error
    finally:
        timer.cancel()
    return QueryResult(columns, rows[:max_rows], truncated=len(rows) > max_rows)
