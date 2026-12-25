"""Look at the raw purchase-order file before cleaning it."""

import duckdb

from procurement.build_table import load_raw
from procurement.download_data import RAW_FILE


def main() -> None:
    con = duckdb.connect()
    load_raw(con, RAW_FILE)
    rows = con.execute("SELECT count(*) FROM raw").fetchone()[0]
    columns = [row[0] for row in con.execute("DESCRIBE raw").fetchall()]
    print(f"Rows: {rows:,}")
    print(f"Columns: {len(columns)}\n")

    for name in columns:
        empty, example = con.execute(
            f'SELECT count(*) FILTER (WHERE "{name}" IS NULL OR trim("{name}") = \'\'), '
            f'any_value("{name}") FROM raw'
        ).fetchone()
        share = 100 * empty / rows if rows else 0
        print(f"{name:<30} empty {share:5.1f}%   e.g. {str(example)[:40]}")


if __name__ == "__main__":
    main()
