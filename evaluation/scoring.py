"""Decide with plain code whether an answer is right. No language model is involved."""

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

import duckdb

from evaluation.cases import Case
from procurement.agent import AgentAnswer
from procurement.database import run_query

NUMBER_TYPES = (int, float, Decimal)
NUMBER_IN_TEXT = re.compile(r"(\d[\d,]*(?:\.\d+)?)(?:\s*(million|billion))?", re.IGNORECASE)
SIZES = {"million": 1e6, "billion": 1e9}

Verdict = Literal["right", "wrong", "not scored"]


@dataclass(frozen=True)
class Score:
    verdict: Verdict
    reason: str = ""  # Empty when the answer is right.


def right_answers(case: Case, con: duckdb.DuckDBPyConnection) -> list[list[tuple]]:
    """Run the reference queries. An empty result means the reference itself is broken."""
    answers = [run_query(con, sql).rows for sql in case.references]
    if any(not rows or None in rows[0] for rows in answers):
        raise ValueError(f"The reference query gives no answer for: {case.question}")
    return answers


def score(case: Case, answer: AgentAnswer, expected: list[list[tuple]]) -> Score:
    """Compare one answer with the right answer or answers."""
    if answer.status == "unavailable":
        return Score("not scored", answer.answer)
    if case.must_decline:
        if answer.status == "answered":
            return Score("wrong", "It should have declined.")
        return Score("right")
    if answer.status != "answered":
        return Score("wrong", "It should have answered.")
    matching = [rows for rows in expected if _same_rows(rows, answer.rows)]
    if not matching:
        return Score("wrong", "The query found the wrong data.")
    if not any(_text_has(rows, answer.answer) for rows in matching):
        return Score("wrong", "The data is right, but the sentence leaves out the answer.")
    return Score("right")


def _same_rows(expected: list[tuple], found: list[tuple]) -> bool:
    """Every expected value must be in the matching row. Extra columns are fine."""
    if len(expected) > 1 and len(found) != len(expected):
        return False
    if len(found) < len(expected):
        return False
    return all(
        all(any(_same_value(value, other) for other in found_row) for value in expected_row)
        for expected_row, found_row in zip(expected, found, strict=False)
    )


def _same_value(expected: object, found: object) -> bool:
    if isinstance(expected, NUMBER_TYPES) and isinstance(found, NUMBER_TYPES):
        return abs(float(expected) - float(found)) < 0.01
    return str(expected).casefold() == str(found).casefold()


def _text_has(expected: list[tuple], text: str) -> bool:
    """The sentence must hold the figures, or the names when there are no figures.

    With figures, names are not checked: the model may write a short name out in full.
    """
    values = [value for row in expected for value in row]
    figures = [float(value) for value in values if isinstance(value, NUMBER_TYPES)]
    if figures:
        return all(_text_has_number(figure, text) for figure in figures)
    return all(str(value).casefold() in text.casefold() for value in values)


def _text_has_number(expected: float, text: str) -> bool:
    for digits, size in NUMBER_IN_TEXT.findall(text):
        number = float(digits.replace(",", "")) * SIZES.get(size.lower(), 1)
        # "$1.8 billion" may be rounded. A number written out in full must be right.
        allowed = 0.01 * abs(expected) if size else 1
        if abs(number - expected) < allowed:
            return True
    return False
