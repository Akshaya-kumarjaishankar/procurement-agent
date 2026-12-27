"""Check that only the right file from the pipeline reaches the agent."""

import hashlib
from pathlib import Path

import duckdb
import pytest

from procurement.build_table import COLUMNS, load_table
from procurement.download_data import download


def write_file(path: Path, columns: dict[str, str] = COLUMNS, rows: int = 2) -> Path:
    """Write a small Parquet file with these columns and empty values."""
    values = ", ".join(f"NULL::{kind} AS {name}" for name, kind in columns.items())
    duckdb.connect().execute(
        f"COPY (SELECT {values} FROM range({rows})) TO '{path.as_posix()}' (FORMAT parquet)"
    )
    return path


def test_file_from_the_pipeline_becomes_the_table(tmp_path: Path) -> None:
    con = duckdb.connect()
    load_table(con, write_file(tmp_path / "orders.parquet"), min_rows=2)
    load_table(con, write_file(tmp_path / "new.parquet", rows=3), min_rows=2)  # A newer export.
    assert con.execute("SELECT count(*) FROM purchase_orders").fetchone() == (3,)


def test_missing_file_is_explained(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="Run the download step first"):
        load_table(duckdb.connect(), tmp_path / "nothing.parquet")


@pytest.mark.parametrize(
    "columns",
    [
        {name: kind for name, kind in COLUMNS.items() if name != "supplier"},
        COLUMNS | {"ordered_amount": "VARCHAR"},
    ],
    ids=["missing column", "wrong type"],
)
def test_changed_columns_stop_the_build(tmp_path: Path, columns: dict[str, str]) -> None:
    file = write_file(tmp_path / "orders.parquet", columns)
    with pytest.raises(ValueError, match="columns are different"):
        load_table(duckdb.connect(), file, min_rows=1)


def test_too_few_rows_stop_the_build(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Only 2 rows found"):
        load_table(duckdb.connect(), write_file(tmp_path / "orders.parquet"))


def test_download_keeps_only_the_expected_file(tmp_path: Path) -> None:
    source, target = tmp_path / "source.bin", tmp_path / "data" / "orders.parquet"
    source.write_bytes(b"clean table")
    download(source.as_uri(), hashlib.sha256(b"clean table").hexdigest(), target)
    assert target.read_bytes() == b"clean table"


def test_changed_download_is_refused(tmp_path: Path) -> None:
    source, target = tmp_path / "source.bin", tmp_path / "data" / "orders.parquet"
    source.write_bytes(b"something else")
    with pytest.raises(ValueError, match="not the expected one"):
        download(source.as_uri(), hashlib.sha256(b"clean table").hexdigest(), target)
    assert list(target.parent.iterdir()) == []
