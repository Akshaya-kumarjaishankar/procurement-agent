"""Ask the agent a question and log everything that happened."""

import json
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from procurement.agent import AgentAnswer, ProcurementAgent

LOG_FILE = Path("logs/questions.jsonl")
logger = logging.getLogger("procurement")


@dataclass(frozen=True)
class LoggedAnswer:
    id: str  # The same id is in the log, so one answer can be traced back.
    seconds: float
    answer: AgentAnswer


def ask_and_log(agent: ProcurementAgent, question: str, log_file: Path = LOG_FILE) -> LoggedAnswer:
    """Answer a question and log it, whether it worked or not."""
    start = time.perf_counter()
    answer = agent.ask(question)
    logged = LoggedAnswer(str(uuid.uuid4()), round(time.perf_counter() - start, 2), answer)
    _write_log(logged, log_file)
    return logged


def _write_log(logged: LoggedAnswer, log_file: Path) -> None:
    """Add one line of JSON with the question, every query tried and the answer."""
    answer = logged.answer
    line = json.dumps(
        {
            "id": logged.id,
            "time": datetime.now(UTC).isoformat(timespec="seconds"),
            "question": answer.question,
            "status": answer.status,
            "attempts": answer.attempts,
            "row_count": len(answer.rows),
            "answer": answer.answer,
            "seconds": logged.seconds,
        }
    )
    logger.info(line)  # Shown in the terminal, and in the cloud's log viewer.
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("a", encoding="utf-8") as file:
        file.write(line + "\n")
