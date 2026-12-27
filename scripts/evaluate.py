"""Ask the agent every test question and count the right answers.

python -m scripts.evaluate baseline
"""

import argparse
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from evaluation.cases import CASES, Case
from evaluation.scoring import Score, right_answers, score
from procurement.agent import AgentAnswer, ProcurementAgent
from procurement.build_table import DB_FILE
from procurement.database import open_database
from procurement.llm import ModelError, load_model

RESULTS_FOLDER = Path("evaluation/results")
PAUSE_SECONDS = 20  # Stay below the free plan's limit of 8,000 tokens a minute.
WAIT_AFTER_LIMIT_SECONDS = 65


def ask_with_retry(
    agent: ProcurementAgent, question: str, sleep: Callable[[float], None] = time.sleep
) -> AgentAnswer:
    """Ask once more after a minute if the model could not be used."""
    answer = agent.ask(question)
    if answer.status == "unavailable":
        print(f"      {answer.answer} Waiting a minute...")
        sleep(WAIT_AFTER_LIMIT_SECONDS)
        answer = agent.ask(question)
    return answer


def evaluate(
    agent: ProcurementAgent,
    con: duckdb.DuckDBPyConnection,
    cases: tuple[Case, ...] = CASES,
    sleep: Callable[[float], None] = time.sleep,
) -> list[dict]:
    """Return one record for each question. Stops early when the model stays unavailable."""
    expected = [right_answers(case, con) for case in cases]  # Before any model call is used.
    records = []
    for number, (case, answers) in enumerate(zip(cases, expected, strict=True), start=1):
        if number > 1:
            sleep(PAUSE_SECONDS)
        answer = ask_with_retry(agent, case.question, sleep)
        result = score(case, answer, answers)
        print_case(number, case, answer, answers, result)
        records.append(to_record(case, answer, answers, result))
        if result.verdict == "not scored":
            break
    return records


def to_record(case: Case, answer: AgentAnswer, expected: list[list[tuple]], result: Score) -> dict:
    return {
        "group": case.group,
        "question": case.question,
        "verdict": result.verdict,
        "reason": result.reason,
        "right_answer": expected or "decline",
        "status": answer.status,
        "answer": answer.answer,
        "attempts": answer.attempts,
    }


def print_case(
    number: int, case: Case, answer: AgentAnswer, expected: list[list[tuple]], result: Score
) -> None:
    print(f"\n{number:>2}. {result.verdict.upper()}: {case.question}")
    print(f"      Agent:  {answer.answer}")
    if result.verdict == "wrong":
        print(f"      Reason: {result.reason}")
        print(f"      Right:  {' or '.join(describe(rows) for rows in expected) or 'decline'}")


def describe(rows: list[tuple]) -> str:
    """Show values the way people read them."""
    return "; ".join(
        ", ".join(value if isinstance(value, str) else f"{value:,}" for value in row)
        for row in rows
    )


def print_summary(records: list[dict]) -> None:
    print("\nRight answers")
    for group in dict.fromkeys(record["group"] for record in records):
        verdicts = [record["verdict"] for record in records if record["group"] == group]
        print(f"  {group:<14} {verdicts.count('right')} of {len(verdicts)}")
    right = sum(record["verdict"] == "right" for record in records)
    print(f"  {'Total':<14} {right} of {len(records)}")


def save(records: list[dict], file: Path, model_name: str) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    content = {
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        "model": model_name,
        "right": sum(record["verdict"] == "right" for record in records),
        "questions": len(records),
        "results": records,
    }
    file.write_text(json.dumps(content, indent=2, default=str) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure how often the agent is right.")
    parser.add_argument("name", help="a name for this run, for example baseline")
    file = RESULTS_FOLDER / f"{parser.parse_args().name}.json"
    if file.exists():
        print(f"{file} exists already. Choose another name, so earlier results are kept.")
        return
    try:
        model = load_model()
    except ModelError as error:
        print(f"FAILED: {error}")
        return
    print(f"{len(CASES)} questions, about {len(CASES) * (PAUSE_SECONDS + 2) // 60} minutes.")
    con = open_database(DB_FILE)
    records = evaluate(ProcurementAgent(model, con), con)
    if len(records) < len(CASES) or records[-1]["verdict"] == "not scored":
        print("\nStopped early, so there is no score and nothing was saved. Try again later.")
        return
    print_summary(records)
    save(records, file, model.model)
    print(f"\nSaved {file}")


if __name__ == "__main__":
    main()
