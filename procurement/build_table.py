"""Put the pipeline's clean table into the small database the agent queries.

The cleaning itself happens in the pipeline:
https://github.com/Akshaya-kumarjaishankar/procurement-pipeline
"""

from pathlib import Path

import duckdb

from procurement.download_data import DATA_FILE

DB_FILE = Path("data/procurement.duckdb")
MIN_ROWS = 500_000  # The year has about 539,000 lines. Far fewer means a broken file.

# What the agent's instructions and tests rely on.
COLUMNS = {
    "po_number": "VARCHAR",
    "line_number": "VARCHAR",
    "order_date": "DATE",
    "fiscal_year": "INTEGER",
    "department": "VARCHAR",
    "supplier": "VARCHAR",
    "supplier_original": "VARCHAR",
    "item_code": "VARCHAR",
    "item": "VARCHAR",
    "contract_number": "VARCHAR",
    "contract_title": "VARCHAR",
    "quantity": "DOUBLE",
    "ordered_amount": "DECIMAL(18,2)",
}


def load_table(con: duckdb.DuckDBPyConnection, path: Path, min_rows: int = MIN_ROWS) -> None:
    """Create the table purchase_orders, or stop when the file is not what we expect."""
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}. Run the download step first.")
    described = con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [str(path)]).fetchall()
    found = {row[0]: row[1] for row in described}
    if found != COLUMNS:
        raise ValueError(f"The columns are different from what the agent expects: {found}")
    rows = con.execute("SELECT count(*) FROM read_parquet(?)", [str(path)]).fetchone()[0]
    if rows < min_rows:
        raise ValueError(f"Only {rows:,} rows found. Expected at least {min_rows:,}.")
    con.execute(
        "CREATE OR REPLACE TABLE purchase_orders AS SELECT * FROM read_parquet(?)", [str(path)]
    )


def main() -> None:
    con = duckdb.connect(str(DB_FILE))
    load_table(con, DATA_FILE)
    rows, orders, amount, suppliers = con.execute(
        "SELECT count(*), count(DISTINCT po_number), sum(ordered_amount), "
        "count(DISTINCT supplier) FROM purchase_orders"
    ).fetchone()
    con.close()
    print(f"Order lines     {rows:,}")
    print(f"Orders          {orders:,}")
    print(f"Ordered amount  ${amount:,.2f}")
    print(f"Suppliers       {suppliers:,}")
    print(f"Saved {DB_FILE} ({DB_FILE.stat().st_size / 1_000_000:.1f} MB)")


if __name__ == "__main__":
    main()
