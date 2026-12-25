"""Ask the agent a question and log everything that happened."""

import json
import logging
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

from procurement.agent import AgentAnswer, ProcurementAgent

LOG_FILE = Path("logs/questions.jsonl")
logger = logging.getLogger("procurement")


def ask_and_log(agent: ProcurementAgent, question: str, log_file: Path = LOG_FILE) -> AgentAnswer:
    """Answer a question and log it, whether it worked or not."""
    start = time.perf_counter()
    answer = agent.ask(question)
    write_log(answer, time.perf_counter() - start, log_file)
    return answer


def write_log(answer: AgentAnswer, seconds: float, log_file: Path) -> None:
    """Add one line of JSON with the question, every query tried and the answer."""
    line = json.dumps(
        {
            "id": str(uuid.uuid4()),
            "time": datetime.now(UTC).isoformat(timespec="seconds"),
            "question": answer.question,
            "status": answer.status,
            "attempts": answer.attempts,
            "row_count": len(answer.rows),
            "answer": answer.answer,
            "seconds": round(seconds, 2),
        }
    )
    logger.info(line)
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with log_file.open("a", encoding="utf-8") as file:
        file.write(line + "\n")
