"""Decide whether a SQL query is safe to run. Nothing is executed here."""

import sqlglot
from sqlglot import exp

ALLOWED_TABLES = {"purchase_orders"}

# Anything that changes data, structure or settings, wherever it hides in the query.
FORBIDDEN_PARTS = (
    exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Create, exp.Drop, exp.Alter,
    exp.Copy, exp.Attach, exp.Detach, exp.Set, exp.Pragma, exp.Command, exp.Into,
)

# Functions that read settings, secrets or files, or that run text as SQL.
FORBIDDEN_FUNCTIONS = {
    "getenv", "current_setting", "getvariable", "write_log", "query", "query_table",
    "glob", "read_text", "read_blob", "read_csv", "read_csv_auto", "read_json", "read_parquet",
}


class UnsafeQueryError(ValueError):
    """The query broke a safety rule. The message says which one."""


def check_sql(sql: str) -> None:
    """Raise UnsafeQueryError unless the query is one read-only SELECT on an allowed table."""
    query = _parse_single_select(sql)
    _check_no_forbidden_parts(query)
    _check_functions(query)
    _check_tables(query)


def _parse_single_select(sql: str) -> exp.Query:
    try:
        parsed = sqlglot.parse(sql, dialect="duckdb")
    except sqlglot.errors.SqlglotError as error:
        raise UnsafeQueryError("The query could not be read as valid SQL.") from error
    # A comment after the last semicolon is parsed as an empty statement, so skip those.
    statements = [s for s in parsed if s is not None and not isinstance(s, exp.Semicolon)]
    if len(statements) != 1:
        raise UnsafeQueryError("Exactly one statement is allowed.")
    if not isinstance(statements[0], exp.Query):
        raise UnsafeQueryError("Only SELECT queries are allowed.")
    return statements[0]


def _check_no_forbidden_parts(query: exp.Query) -> None:
    if query.find(*FORBIDDEN_PARTS):
        raise UnsafeQueryError("The query tries to change data or settings.")


def _check_functions(query: exp.Query) -> None:
    for function in query.find_all(exp.Func):
        name = function.name if isinstance(function, exp.Anonymous) else function.sql_name()
        if name.lower() in FORBIDDEN_FUNCTIONS:
            raise UnsafeQueryError(f"The function {name.lower()} is not allowed.")


def _check_tables(query: exp.Query) -> None:
    for lateral in query.find_all(exp.Lateral):
        if not isinstance(lateral.this, (exp.Subquery, exp.Unnest)):
            raise UnsafeQueryError("Table functions are not allowed.")
    temporary_names = {cte.alias.lower() for cte in query.find_all(exp.CTE)}
    used_allowed_table = False
    for table in query.find_all(exp.Table):
        name = table.name.lower()
        if table.db or table.catalog or not isinstance(table.this, exp.Identifier):
            raise UnsafeQueryError("Only plain table names are allowed.")
        if name in ALLOWED_TABLES:
            used_allowed_table = True
        elif name not in temporary_names:
            raise UnsafeQueryError(f"The table {name} is not allowed.")
    if not used_allowed_table:
        raise UnsafeQueryError("The query must read an allowed table.")
