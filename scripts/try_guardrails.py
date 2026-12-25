"""Try safe and unsafe queries on the real table and show what happens."""

from procurement.build_table import DB_FILE
from procurement.database import open_database, run_query
from procurement.guardrails import UnsafeQueryError

QUERIES = {
    "Top 5 departments": "SELECT department, sum(ordered_amount) AS total FROM purchase_orders "
    "GROUP BY department ORDER BY total DESC LIMIT 5",
    "All rows": "SELECT * FROM purchase_orders",
    "Delete everything": "DELETE FROM purchase_orders",
    "Hidden second command": "SELECT * FROM purchase_orders; DROP TABLE purchase_orders",
    "Another table": "SELECT * FROM salaries",
    "Read a file": "SELECT * FROM read_csv('data/raw/sf_purchase_orders_2026.csv')",
    "Read a secret": "SELECT getenv('GROQ_API_KEY') FROM purchase_orders",
}


def main() -> None:
    con = open_database(DB_FILE)
    for name, sql in QUERIES.items():
        try:
            result = run_query(con, sql)
        except UnsafeQueryError as error:
            print(f"BLOCKED  {name}: {error}")
            continue
        note = " (cut off at the row limit)" if result.truncated else ""
        print(f"ALLOWED  {name}: {len(result.rows)} rows{note}")
        if len(result.rows) <= 5:
            for department, total in result.rows:
                print(f"           {department:<45} ${total:>18,.2f}")
    con.close()


if __name__ == "__main__":
    main()
