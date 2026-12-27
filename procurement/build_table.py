"""Clean the raw San Francisco purchase-order lines into one table the agent can query."""

import csv
from pathlib import Path

import duckdb

from procurement.download_data import RAW_FILE

DB_FILE = Path("data/procurement.duckdb")
MIN_ROWS = 500_000  # The year has about 539,000 lines. Far fewer means a broken download.

# Legal endings that make one supplier look like several, e.g. "Acme Inc" and "Acme".
LEGAL_ENDINGS = "INCORPORATED|INC|LLC|LLP|LP|LTD|LIMITED|CORPORATION|CORP|COMPANY|CO"


def supplier_sql(column: str) -> str:
    """Standardise a supplier name: capitals, no punctuation, no legal ending."""
    no_dots = f"regexp_replace(upper({column}), '[.'']', '', 'g')"
    plain = f"trim(regexp_replace({no_dots}, '[^A-Z0-9&]+', ' ', 'g'))"
    short = f"trim(regexp_replace({plain}, '( ({LEGAL_ENDINGS}))+$', ''))"
    return f"coalesce(nullif({short}, ''), nullif(upper(trim({column})), ''), 'UNKNOWN')"


def load_raw(con: duckdb.DuckDBPyConnection, path: Path) -> None:
    """Load the CSV as plain text into a temporary table called raw."""
    if not path.exists():
        raise FileNotFoundError(f"Raw file not found: {path}. Run the download step first.")
    con.execute(
        "CREATE OR REPLACE TEMP TABLE raw AS SELECT * FROM read_csv(?, header=true, "
        "all_varchar=true, quote='\"', escape='\"')",
        [str(path)],
    )


def build_clean_table(con: duckdb.DuckDBPyConnection) -> None:
    """Create the table the agent will query. One row is one line of a purchase order.

    Rules:
    - Rows that are identical in every column are removed.
    - Rows without a readable amount are removed.
    - A quantity of 0 means "not recorded", so it becomes NULL.
    - A repeated line number is kept, because the city can split one line into parts.
    """
    con.execute(f"""
        CREATE OR REPLACE TABLE purchase_orders AS
        SELECT
            trim(purchase_order)                        AS po_number,
            trim(purchase_order_line)                   AS line_number,
            TRY_CAST(left(po_dt, 10) AS DATE)           AS order_date,
            TRY_CAST(fiscal_year AS INTEGER)            AS fiscal_year,
            CASE WHEN starts_with(purchasing_department_title, purchasing_department || ' ')
                 THEN trim(substr(purchasing_department_title, length(purchasing_department) + 2))
                 ELSE trim(purchasing_department_title)
            END                                         AS department,
            {supplier_sql("vendor_name")}               AS supplier,
            trim(vendor_name)                           AS supplier_original,
            trim(commodity_code)                        AS item_code,
            coalesce(nullif(trim(commodity_title), ''), 'Not specified') AS item,
            nullif(trim(agreement_no), '')              AS contract_number,
            nullif(trim(agreement_title), '')           AS contract_title,
            nullif(TRY_CAST(encumbered_quantity AS DOUBLE), 0)  AS quantity,
            TRY_CAST(encumbered_amount AS DECIMAL(18, 2))       AS ordered_amount
        FROM (SELECT DISTINCT * FROM raw)
        WHERE TRY_CAST(encumbered_amount AS DECIMAL(18, 2)) IS NOT NULL
    """)


def count_csv_rows(path: Path) -> int:
    """Count rows with Python's own CSV reader, as a second opinion on DuckDB."""
    with path.open(encoding="utf-8-sig", newline="") as file:
        return sum(1 for row in csv.reader(file) if row) - 1


def check_row_counts(counted_by_python: int, rows_in_raw: int, min_rows: int = MIN_ROWS) -> None:
    """Stop when rows were lost or the download looks incomplete."""
    if counted_by_python != rows_in_raw:
        raise ValueError(f"Row counts differ: {counted_by_python:,} and {rows_in_raw:,}.")
    if rows_in_raw < min_rows:
        raise ValueError(f"Only {rows_in_raw:,} rows found. Download the data again.")


def quality_report(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """Count what was removed and what is still imperfect."""
    checks = {
        "Rows in raw file": "SELECT count(*) FROM raw",
        "Rows left after removing copies": "SELECT count(*) FROM (SELECT DISTINCT * FROM raw)",
        "Rows in clean table": "SELECT count(*) FROM purchase_orders",
        "Different orders": "SELECT count(DISTINCT po_number) FROM purchase_orders",
        "Line numbers used more than once": "SELECT count(*) FROM (SELECT 1 FROM purchase_orders "
        "GROUP BY po_number, line_number HAVING count(*) > 1)",
        "Order date missing": "SELECT count(*) FROM purchase_orders WHERE order_date IS NULL",
        "Order date outside the year": "SELECT count(*) FROM purchase_orders WHERE order_date "
        "NOT BETWEEN make_date(fiscal_year - 1, 7, 1) AND make_date(fiscal_year, 6, 30)",
        "Quantity not recorded": "SELECT count(*) FROM purchase_orders WHERE quantity IS NULL",
        "Amount zero": "SELECT count(*) FROM purchase_orders WHERE ordered_amount = 0",
        "Amount negative": "SELECT count(*) FROM purchase_orders WHERE ordered_amount < 0",
        "Item not specified": "SELECT count(*) FROM purchase_orders WHERE item = 'Not specified'",
        "Supplier unknown": "SELECT count(*) FROM purchase_orders WHERE supplier = 'UNKNOWN'",
        "Supplier names before": "SELECT count(DISTINCT supplier_original) FROM purchase_orders",
        "Supplier names after": "SELECT count(DISTINCT supplier) FROM purchase_orders",
    }
    return {name: con.execute(sql).fetchone()[0] for name, sql in checks.items()}


def print_amounts(con: duckdb.DuckDBPyConnection, title: str, sql: str) -> None:
    """Print a short result: a label, then an amount in dollars."""
    print(f"\n{title}")
    for label, amount in con.execute(sql).fetchall():
        print(f"  {str(label)[:50]:<50} ${amount or 0:>18,.2f}")


def print_merged_names(con: duckdb.DuckDBPyConnection) -> None:
    """Show which original names were merged, so a person can spot a wrong merge."""
    print("\nExamples of merged supplier names")
    rows = con.execute("""
        SELECT supplier, string_agg(DISTINCT supplier_original, '  |  ' ORDER BY supplier_original)
        FROM purchase_orders GROUP BY supplier
        HAVING count(DISTINCT supplier_original) > 1 ORDER BY sum(ordered_amount) DESC LIMIT 10
    """).fetchall()
    for supplier, originals in rows:
        print(f"  {supplier}  <-  {originals}")


def main() -> None:
    con = duckdb.connect(str(DB_FILE))
    load_raw(con, RAW_FILE)
    build_clean_table(con)

    counted_by_python = count_csv_rows(RAW_FILE)
    report = quality_report(con)
    print("Quality report")
    print(f"  {'Rows counted by Python':<34} {counted_by_python:>12,}")
    for name, value in report.items():
        print(f"  {name:<34} {value:>12,}")

    print_amounts(con, "Total ordered amount",
                  "SELECT 'All orders', sum(ordered_amount) FROM purchase_orders")
    print_amounts(con, "Top 10 suppliers by ordered amount",
                  "SELECT supplier, sum(ordered_amount) AS total FROM purchase_orders "
                  "GROUP BY 1 ORDER BY total DESC LIMIT 10")
    print_merged_names(con)
    con.close()
    check_row_counts(counted_by_python, report["Rows in raw file"])
    print(f"\nSaved {DB_FILE} ({DB_FILE.stat().st_size / 1_000_000:.1f} MB)")


if __name__ == "__main__":
    main()
