"""Check the cleaning rules on small values where we know the right answer."""

from datetime import date

import duckdb
import pytest

from procurement.build_table import build_clean_table, check_row_counts, supplier_sql

RAW_COLUMNS = [
    "fiscal_year", "po_dt", "purchase_order", "purchase_order_line", "agreement_no",
    "agreement_title", "purchasing_department", "purchasing_department_title",
    "commodity_code", "commodity_title", "vendor_name", "encumbered_quantity",
    "encumbered_amount",
]
GOOD_ROW = {
    "fiscal_year": "2026", "po_dt": "2025-07-01T00:00:00.000", "purchase_order": "0001",
    "purchase_order_line": "01", "agreement_no": "", "agreement_title": "",
    "purchasing_department": "DPH", "purchasing_department_title": "DPH Public Health",
    "commodity_code": "26900", "commodity_title": "Gloves", "vendor_name": "Acme Inc",
    "encumbered_quantity": "2", "encumbered_amount": "10.50",
}


def clean(*changes: dict[str, str]) -> list[dict[str, object]]:
    """Build the clean table from copies of GOOD_ROW, each with some values changed."""
    con = duckdb.connect()
    con.execute(f"CREATE TEMP TABLE raw ({', '.join(f'{c} VARCHAR' for c in RAW_COLUMNS)})")
    for change in changes:
        row = GOOD_ROW | change
        marks = ", ".join("?" for _ in RAW_COLUMNS)
        con.execute(f"INSERT INTO raw VALUES ({marks})", [row[c] for c in RAW_COLUMNS])
    build_clean_table(con)
    result = con.execute("SELECT * FROM purchase_orders ORDER BY ordered_amount")
    names = [column[0] for column in result.description]
    return [dict(zip(names, values)) for values in result.fetchall()]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("TURNER CONSTRUCTION CO", "TURNER CONSTRUCTION"),
        ("Turner Construction Company, Inc.", "TURNER CONSTRUCTION"),
        (" turner  construction, L.L.C. ", "TURNER CONSTRUCTION"),
        ("AT&T Corp.", "AT&T"),
        ("Costco Wholesale", "COSTCO WHOLESALE"),
        ("", "UNKNOWN"),
    ],
)
def test_supplier_names(raw: str, expected: str) -> None:
    con = duckdb.connect()
    sql = f"SELECT {supplier_sql('name')} FROM (SELECT ? AS name)"
    assert con.execute(sql, [raw]).fetchone()[0] == expected


def test_values_get_the_right_type() -> None:
    row = clean({})[0]
    assert row["order_date"] == date(2025, 7, 1)
    assert float(row["ordered_amount"]) == 10.5
    assert row["department"] == "Public Health"


def test_zero_quantity_means_not_recorded() -> None:
    assert clean({"encumbered_quantity": "0"})[0]["quantity"] is None


def test_identical_rows_are_removed() -> None:
    assert len(clean({}, {})) == 1


def test_split_order_line_is_kept() -> None:
    assert len(clean({}, {"encumbered_amount": "99.00"})) == 2


def test_row_without_amount_is_removed() -> None:
    assert len(clean({}, {"encumbered_amount": ""})) == 1


def test_credits_stay_negative() -> None:
    assert float(clean({"encumbered_amount": "-5.00"})[0]["ordered_amount"]) == -5


@pytest.mark.parametrize(("counted", "raw"), [(600_000, 599_999), (10, 10)])
def test_lost_rows_or_a_small_download_stop_the_build(counted: int, raw: int) -> None:
    with pytest.raises(ValueError):
        check_row_counts(counted, raw)


def test_a_complete_download_is_accepted() -> None:
    check_row_counts(538_783, 538_783)
