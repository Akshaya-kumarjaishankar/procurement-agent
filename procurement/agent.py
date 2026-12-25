"""The agent: question -> SQL -> safety check -> result -> answer."""

import json
import re
from dataclasses import dataclass, field
from typing import Literal, TypedDict

import duckdb
from langgraph.graph import END, START, StateGraph

from procurement.database import QueryResult, QueryTimeoutError, run_query
from procurement.guardrails import UnsafeQueryError
from procurement.llm import LanguageModel, ModelError
from procurement.prompts import ANSWER_INSTRUCTIONS, SQL_INSTRUCTIONS

MAX_ATTEMPTS = 3
ROWS_SHOWN_TO_MODEL = 20
CANNOT_ANSWER = "CANNOT_ANSWER:"

# "failed" means no working query was found. "unavailable" means the model could not be used.
Status = Literal["answered", "not_answerable", "failed", "unavailable"]


class State(TypedDict):
    """What the steps of the graph pass to each other."""

    question: str
    attempts: list[dict[str, str]]  # Every SQL query tried, with its error ("" if it worked).
    result: QueryResult | None
    status: Status
    answer: str


@dataclass(frozen=True)
class AgentAnswer:
    question: str
    status: Status
    answer: str
    sql: str | None = None
    columns: list[str] = field(default_factory=list)
    rows: list[tuple] = field(default_factory=list)
    truncated: bool = False
    attempts: list[dict[str, str]] = field(default_factory=list)


class ProcurementAgent:
    """Answers questions with a language model and a locked database."""

    def __init__(self, model: LanguageModel, con: duckdb.DuckDBPyConnection) -> None:
        self._model = model
        self._con = con
        names = run_query(
            con, "SELECT DISTINCT department FROM purchase_orders ORDER BY department"
        ).rows
        self._sql_instructions = SQL_INSTRUCTIONS.format(
            departments=", ".join(row[0] for row in names if row[0])
        )
        self._graph = self._build_graph()

    def ask(self, question: str) -> AgentAnswer:
        """Answer one question."""
        start: State = {
            "question": question, "attempts": [], "result": None, "status": "failed", "answer": "",
        }
        end = self._graph.invoke(start)
        result = end["result"]
        worked = result is not None
        return AgentAnswer(
            question=question,
            status=end["status"],
            answer=end["answer"],
            sql=end["attempts"][-1]["sql"] if worked else None,
            columns=result.columns if worked else [],
            rows=result.rows if worked else [],
            truncated=result.truncated if worked else False,
            attempts=end["attempts"],
        )

    def _build_graph(self):
        graph = StateGraph(State)
        graph.add_node("write_sql", self._write_sql)
        graph.add_node("run_sql", self._run_sql)
        graph.add_node("write_answer", self._write_answer)
        graph.add_node("give_up", self._give_up)
        graph.add_edge(START, "write_sql")
        graph.add_conditional_edges("write_sql", self._after_write_sql, ["run_sql", END])
        graph.add_conditional_edges(
            "run_sql", self._after_run_sql, ["write_answer", "write_sql", "give_up"]
        )
        graph.add_edge("write_answer", END)
        graph.add_edge("give_up", END)
        return graph.compile()

    # Steps: each one returns only the values it changes.

    def _write_sql(self, state: State) -> dict:
        message = f"Question: {state['question']}"
        if state["attempts"]:
            last = state["attempts"][-1]
            message += (
                f"\n\nYour last query failed.\nQuery: {last['sql']}\nError: {last['error']}"
                "\nWrite a corrected query."
            )
        try:
            reply = _clean_reply(self._model.complete(self._sql_instructions, message))
        except ModelError as error:
            return {"status": "unavailable", "answer": str(error)}
        if reply.upper().startswith(CANNOT_ANSWER):
            reason = reply[len(CANNOT_ANSWER):].strip()
            return {"status": "not_answerable", "answer": f"I can't answer that. {reason}".strip()}
        return {"attempts": [*state["attempts"], {"sql": reply, "error": ""}]}

    def _run_sql(self, state: State) -> dict:
        *earlier, current = state["attempts"]
        try:
            return {"result": run_query(self._con.cursor(), current["sql"])}
        except (UnsafeQueryError, QueryTimeoutError, duckdb.Error) as error:
            return {"attempts": [*earlier, {"sql": current["sql"], "error": str(error)}]}

    def _write_answer(self, state: State) -> dict:
        result = state["result"]
        shown = result.rows[:ROWS_SHOWN_TO_MODEL]
        message = (
            f"Question: {state['question']}\n"
            f"Columns: {json.dumps(result.columns)}\n"
            f"Rows: {json.dumps(shown, default=str)}\n"
            f"Cut off: {'yes' if result.truncated or len(result.rows) > len(shown) else 'no'}"
        )
        try:
            answer = self._model.complete(ANSWER_INSTRUCTIONS, message)
        except ModelError as error:
            return {"status": "unavailable", "answer": str(error)}
        return {"status": "answered", "answer": answer}

    def _give_up(self, state: State) -> dict:
        return {
            "status": "failed",
            "answer": "I couldn't write a working query for that question. Try rephrasing it.",
        }

    # Decisions: where to go next.

    def _after_write_sql(self, state: State) -> str:
        return END if state["answer"] else "run_sql"  # An answer here means: stop early.

    def _after_run_sql(self, state: State) -> str:
        if state["result"] is not None:
            return "write_answer"
        return "write_sql" if len(state["attempts"]) < MAX_ATTEMPTS else "give_up"


def _clean_reply(reply: str) -> str:
    """Remove the ```sql ... ``` box that models often put around a query."""
    match = re.search(r"```(?:sql)?\s*(.*?)```", reply, flags=re.DOTALL | re.IGNORECASE)
    return (match.group(1) if match else reply).strip()
