"""The web API: other programs send a question and get an answer back."""

import logging
import os
import secrets
import sys
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from threading import Lock
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, StringConstraints

from procurement.agent import ProcurementAgent, Status
from procurement.build_table import DB_FILE
from procurement.database import open_database
from procurement.llm import load_model
from procurement.service import LoggedAnswer, ask_and_log

MAX_QUESTIONS_PER_MINUTE = 5  # Protects the model's free limit.

Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=300)]
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


class AskRequest(BaseModel):
    question: Question


class AskResponse(BaseModel):
    id: str
    status: Status
    answer: str
    sql: str | None
    columns: list[str]
    rows: list[list[str | int | float | None]]
    truncated: bool
    seconds: float


class RateLimiter:
    """Allows a fixed number of questions in any 60 seconds."""

    def __init__(self, limit: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._limit = limit
        self._clock = clock
        self._times: deque[float] = deque()
        self._lock = Lock()

    def allow(self) -> bool:
        with self._lock:
            now = self._clock()
            while self._times and now - self._times[0] >= 60:
                self._times.popleft()
            if len(self._times) >= self._limit:
                return False
            self._times.append(now)
            return True


def load_agent() -> ProcurementAgent:
    """Create the real agent: the chosen model and the locked database."""
    return ProcurementAgent(load_model(), open_database(DB_FILE))


def check_api_key(key: Annotated[str | None, Depends(api_key_header)]) -> None:
    """Require the right key when the APP_API_KEY setting is filled in."""
    expected = os.getenv("APP_API_KEY", "").strip()
    if expected and not secrets.compare_digest((key or "").encode(), expected.encode()):
        raise HTTPException(401, "A valid X-API-Key is required.")


def create_app(agent_factory: Callable[[], ProcurementAgent] = load_agent) -> FastAPI:
    """Build the app. Tests pass in an agent with a fake model."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        _log_to_terminal()
        app.state.agent = agent_factory()  # Once at the start, so a bad setting fails early.
        app.state.limiter = RateLimiter(MAX_QUESTIONS_PER_MINUTE)
        yield

    app = FastAPI(
        title="Procurement agent",
        description="Ask questions about San Francisco purchase orders, July 2025 to June 2026.",
        lifespan=lifespan,
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        """Say whether the app is running. Does not use the model."""
        return {"status": "ok"}

    @app.post("/ask", dependencies=[Depends(check_api_key)])
    def ask(body: AskRequest, request: Request, response: Response) -> AskResponse:
        """Answer one question."""
        if not request.app.state.limiter.allow():
            raise HTTPException(429, "Too many questions. Try again in a minute.")
        logged = ask_and_log(request.app.state.agent, body.question)
        if logged.answer.status == "unavailable":
            response.status_code = 503
        return _to_response(logged)

    return app


def _to_response(logged: LoggedAnswer) -> AskResponse:
    answer = logged.answer
    return AskResponse(
        id=logged.id,
        status=answer.status,
        answer=answer.answer,
        sql=answer.sql,
        columns=answer.columns,
        rows=[[_to_json(value) for value in row] for row in answer.rows],
        truncated=answer.truncated,
        seconds=logged.seconds,
    )


def _to_json(value: object) -> str | int | float | None:
    """Turn database values into types that JSON knows."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, date):
        return value.isoformat()
    return value if isinstance(value, (str, int, float)) or value is None else str(value)


def _log_to_terminal() -> None:
    logger = logging.getLogger("procurement")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        logger.addHandler(logging.StreamHandler(sys.stdout))


app = create_app()
