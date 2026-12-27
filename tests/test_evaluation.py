"""Check the scoring itself: a wrong ruler gives wrong scores."""

import json
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest

from evaluation.cases import CASES, Case
from evaluation.scoring import right_answers, score
from procurement.agent import AgentAnswer, ProcurementAgent
from procurement.database import open_database
from procurement.llm import ModelError
from scripts.evaluate import evaluate, save

TOTAL = "SELECT sum(ordered_amount) FROM purchase_orders"
TOP = (
    "SELECT department FROM purchase_orders "
    "GROUP BY department ORDER BY sum(ordered_amount) DESC LIMIT 1"
)
NUMBER_CASE = Case("number", "How much?", (TOTAL,))
DECLINE_CASE = Case("must decline", "Who was late?")


class FakeModel:
    def __init__(self, *replies: str | Exception) -> None:
        self._replies = list(replies)

    def complete(self, instructions: str, message: str) -> str:
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def con(tmp_path: Path) -> Iterator[duckdb.DuckDBPyConnection]:
    path = tmp_path / "test.duckdb"
    with duckdb.connect(str(path)) as writer:
        writer.execute("""
            CREATE TABLE purchase_orders AS SELECT * FROM (VALUES
                ('1', DATE '2025-07-10', 'Public Health', 'ACME', 'C1', 500.00::DECIMAL(18, 2)),
                ('2', DATE '2025-12-31', 'Airport Commission', 'TURNER', NULL, 400.00),
                ('3', DATE '2025-12-01', 'Airport Commission', 'ACME', 'C1', 300.00),
                ('4', DATE '2026-01-05', 'Public Library', 'MEDLINE', NULL, 20.00),
                ('5', NULL, 'Public Works', 'BOLT', 'C2', 10.00)
            ) AS t(po_number, order_date, department, supplier, contract_number, ordered_amount)
        """)
    connection = open_database(path)
    yield connection
    connection.close()


def answered(text: str, *rows: tuple) -> AgentAnswer:
    return AgentAnswer("q", "answered", text, rows=list(rows))


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.question)
def test_every_reference_query_gives_an_answer(
    case: Case, con: duckdb.DuckDBPyConnection
) -> None:
    assert len(right_answers(case, con)) == len(case.references)


def test_reference_queries_give_the_right_values(con: duckdb.DuckDBPyConnection) -> None:
    found = {case.question: right_answers(case, con) for case in CASES}
    assert found["How many purchase orders were placed in December 2025?"] == [[(2,)]]
    assert found["How much was ordered without a contract?"] == [[(Decimal("420.00"),)]]
    # Highest total and largest single order are different departments here.
    assert found["Who is the largest order placed customer"] == [
        [("Airport Commission",)], [("Public Health",)],
    ]


def test_questions_are_unique() -> None:
    assert len({case.question for case in CASES}) == len(CASES)


def test_reference_without_a_result_is_an_error(con: duckdb.DuckDBPyConnection) -> None:
    case = Case("number", "?", (f"{TOTAL} WHERE department = 'Spelled Wrong'",))
    with pytest.raises(ValueError, match="gives no answer"):
        right_answers(case, con)


@pytest.mark.parametrize(
    ("text", "rows", "verdict"),
    [
        ("The city ordered $1,230.50.", [(1230.5,)], "right"),
        ("The city ordered $1,230.50 in 5 orders.", [(1230.5, 5)], "right"),
        ("The city ordered $1,231.", [(1230.5,)], "right"),
        ("The city ordered $9,999.00.", [(1230.5,)], "wrong"),  # Wrong sentence.
        ("The city ordered $1,230.50.", [(9999,)], "wrong"),  # Wrong data.
        ("No matching orders were found.", [], "wrong"),
    ],
)
def test_a_number_must_be_in_the_data_and_in_the_sentence(
    text: str, rows: list[tuple], verdict: str
) -> None:
    result = score(NUMBER_CASE, answered(text, *rows), [[(Decimal("1230.50"),)]])
    assert result.verdict == verdict


@pytest.mark.parametrize(
    ("text", "verdict"),
    [("About $1.84 billion.", "right"), ("About $1.7 billion.", "wrong"),
     ("About $1.84 million.", "wrong")],
)
def test_rounded_amounts_in_the_sentence(text: str, verdict: str) -> None:
    amount = 1_837_514_938.70
    assert score(NUMBER_CASE, answered(text, (amount,)), [[(amount,)]]).verdict == verdict


def test_a_list_needs_the_right_names_in_the_right_order() -> None:
    case, expected = Case("ranking", "Top 2?", (TOP,)), [[("ACME",), ("BOLT",)]]
    text = "The top suppliers are Acme and Bolt."
    assert score(case, answered(text, ("ACME", 9), ("BOLT", 5)), expected).verdict == "right"
    assert score(case, answered(text, ("BOLT", 5), ("ACME", 9)), expected).verdict == "wrong"
    assert score(case, answered(text, ("ACME", 9)), expected).verdict == "wrong"
    assert score(
        case, answered(text, ("ACME", 9), ("BOLT", 5), ("COG", 1)), expected
    ).verdict == "wrong"


def test_any_accepted_reading_is_right_but_a_supplier_is_not() -> None:
    case = Case("own words", "Largest customer", (TOP, TOP))
    expected = [[("Airport",)], [("Health",)]]
    assert score(case, answered("Airport.", ("Airport", 9)), expected).verdict == "right"
    assert score(case, answered("Health.", ("Health", 9)), expected).verdict == "right"
    assert score(case, answered("From TURNER.", ("TURNER", 9)), expected).verdict == "wrong"


def test_declining_is_right_only_when_it_must() -> None:
    declined = AgentAnswer("q", "not_answerable", "I can't answer that.")
    assert score(DECLINE_CASE, declined, []).verdict == "right"
    assert score(DECLINE_CASE, answered("ACME was late.", ("ACME",)), []).verdict == "wrong"
    assert score(NUMBER_CASE, declined, [[(1,)]]).verdict == "wrong"


def test_a_model_that_is_down_does_not_count_as_wrong() -> None:
    down = AgentAnswer("q", "unavailable", "The limit is reached.")
    assert score(NUMBER_CASE, down, [[(1,)]]).verdict == "not scored"
    assert score(DECLINE_CASE, down, []).verdict == "not scored"


def test_run_waits_retries_and_saves(con: duckdb.DuckDBPyConnection, tmp_path: Path) -> None:
    model = FakeModel(
        TOTAL, "The city ordered $1,230.00.", ModelError("Limit."), "CANNOT_ANSWER: No."
    )
    waits: list[float] = []
    records = evaluate(
        ProcurementAgent(model, con), con, (NUMBER_CASE, DECLINE_CASE), waits.append
    )
    assert [record["verdict"] for record in records] == ["right", "right"]
    assert waits == [20, 65]
    save(records, tmp_path / "results" / "run.json", "fake")
    saved = json.loads((tmp_path / "results" / "run.json").read_text())
    assert (saved["right"], saved["questions"], saved["model"]) == (2, 2, "fake")


def test_run_stops_when_the_model_stays_down(con: duckdb.DuckDBPyConnection) -> None:
    model = FakeModel(ModelError("Limit."), ModelError("Limit."))
    records = evaluate(
        ProcurementAgent(model, con), con, (NUMBER_CASE, DECLINE_CASE), lambda _: None
    )
    assert [record["verdict"] for record in records] == ["not scored"]
