"""Check the agent's steps with a fake model, so the tests are fast, free and repeatable."""

import json
from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest

from procurement.agent import MAX_ATTEMPTS, ProcurementAgent
from procurement.database import open_database
from procurement.llm import ModelError
from procurement.service import ask_and_log

GOOD_SQL = (
    "SELECT supplier, sum(ordered_amount) AS total "
    "FROM purchase_orders GROUP BY 1 ORDER BY 2 DESC"
)


class FakeModel:
    """Gives prepared replies in order and remembers what it was asked."""

    def __init__(self, *replies: str | Exception) -> None:
        self._replies = list(replies)
        self.calls: list[tuple[str, str]] = []

    def complete(self, instructions: str, message: str) -> str:
        self.calls.append((instructions, message))
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def con(tmp_path: Path) -> Iterator[duckdb.DuckDBPyConnection]:
    path = tmp_path / "test.duckdb"
    with duckdb.connect(str(path)) as writer:
        writer.execute(
            "CREATE TABLE purchase_orders AS SELECT * FROM (VALUES "
            "('Airport', 'ACME', 100.0), ('Library', 'ACME', 50.0), ('Library', 'BOLT', 20.0)"
            ") AS t(department, supplier, ordered_amount)"
        )
    connection = open_database(path)
    yield connection
    connection.close()


def test_question_becomes_sql_and_then_an_answer(con: duckdb.DuckDBPyConnection) -> None:
    model = FakeModel(GOOD_SQL, "ACME had the highest ordered amount, $150.00.")
    answer = ProcurementAgent(model, con).ask("Who is the top supplier?")
    assert answer.status == "answered"
    assert answer.answer == "ACME had the highest ordered amount, $150.00."
    assert answer.sql == GOOD_SQL
    assert answer.rows == [("ACME", 150), ("BOLT", 20)]
    assert "Airport, Library" in model.calls[0][0]  # The model gets the real department names.
    assert "150" in model.calls[1][1]  # The model gets the result.


def test_sql_in_a_code_box_is_cleaned(con: duckdb.DuckDBPyConnection) -> None:
    model = FakeModel(f"Here it is:\n```sql\n{GOOD_SQL}\n```", "ok")
    assert ProcurementAgent(model, con).ask("Top supplier?").sql == GOOD_SQL


def test_model_gets_the_error_and_can_fix_its_query(con: duckdb.DuckDBPyConnection) -> None:
    model = FakeModel("SELECT wrong_column FROM purchase_orders", GOOD_SQL, "ok")
    answer = ProcurementAgent(model, con).ask("Top supplier?")
    assert answer.status == "answered"
    assert len(answer.attempts) == 2
    assert "wrong_column" in model.calls[1][1]


def test_unsafe_sql_is_never_run(con: duckdb.DuckDBPyConnection) -> None:
    model = FakeModel(*["DELETE FROM purchase_orders"] * MAX_ATTEMPTS)
    answer = ProcurementAgent(model, con).ask("Delete everything")
    assert answer.status == "failed"
    assert [a["error"] for a in answer.attempts] == ["Only SELECT queries are allowed."] * 3
    assert con.execute("SELECT count(*) FROM purchase_orders").fetchone() == (3,)


def test_question_outside_the_data_is_declined(con: duckdb.DuckDBPyConnection) -> None:
    model = FakeModel("CANNOT_ANSWER: The table has no delivery dates.")
    answer = ProcurementAgent(model, con).ask("Which suppliers were late?")
    assert answer.status == "not_answerable"
    assert answer.answer == "I can't answer that. The table has no delivery dates."
    assert answer.sql is None


def test_everything_is_logged(con: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    log_file = tmp_path / "logs" / "questions.jsonl"
    model = FakeModel(GOOD_SQL, "ok", ModelError("The model's free limit is reached."))
    agent = ProcurementAgent(model, con)
    ask_and_log(agent, "Top supplier?", log_file)
    second_answer = ask_and_log(agent, "Another question", log_file)
    first, second = [json.loads(line) for line in log_file.read_text().splitlines()]
    assert first["question"] == "Top supplier?"
    assert first["attempts"] == [{"sql": GOOD_SQL, "error": ""}]
    assert (first["answer"], first["row_count"], first["status"]) == ("ok", 2, "answered")
    assert second["id"] == second_answer.id
    assert second["status"] == "unavailable"
    assert second["answer"] == "The model's free limit is reached."


def test_queries_are_kept_when_the_model_stops_halfway(con: duckdb.DuckDBPyConnection) -> None:
    model = FakeModel(GOOD_SQL, ModelError("The model's free limit is reached."))
    answer = ProcurementAgent(model, con).ask("Top supplier?")
    assert answer.status == "unavailable"
    assert answer.attempts == [{"sql": GOOD_SQL, "error": ""}]
