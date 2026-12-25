"""Check the web API with a fake model."""

from collections.abc import Iterator
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from procurement import service
from procurement.agent import ProcurementAgent
from procurement.api import MAX_QUESTIONS_PER_MINUTE, RateLimiter, create_app
from procurement.database import open_database
from procurement.llm import ModelError

SQL = "SELECT supplier, ordered_amount, order_date FROM purchase_orders"


class FakeModel:
    """Writes the same query and answer every time, or fails when asked to."""

    broken = False

    def complete(self, instructions: str, message: str) -> str:
        if self.broken:
            raise ModelError("The model's free limit is reached. Try again later.")
        return SQL if "DuckDB" in instructions else "The city ordered $10.50 from ACME."


@pytest.fixture
def model() -> FakeModel:
    return FakeModel()


@pytest.fixture
def client(
    tmp_path: Path, model: FakeModel, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    monkeypatch.chdir(tmp_path)  # Keeps test logs out of the project.
    monkeypatch.delenv("APP_API_KEY", raising=False)
    path = tmp_path / "test.duckdb"
    with duckdb.connect(str(path)) as writer:
        writer.execute(
            "CREATE TABLE purchase_orders AS SELECT 'Library' AS department, 'ACME' AS supplier, "
            "CAST(10.50 AS DECIMAL(18, 2)) AS ordered_amount, DATE '2025-07-01' AS order_date"
        )
    con = open_database(path)
    with TestClient(create_app(lambda: ProcurementAgent(model, con))) as test_client:
        yield test_client
    con.close()


def test_health(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_ask_returns_the_answer_and_the_evidence(client: TestClient) -> None:
    reply = client.post("/ask", json={"question": "Who got the most orders?"})
    body = reply.json()
    assert reply.status_code == 200
    assert body["status"] == "answered"
    assert body["answer"] == "The city ordered $10.50 from ACME."
    assert body["sql"] == SQL
    assert body["rows"] == [["ACME", 10.5, "2025-07-01"]]
    assert body["id"] in service.LOG_FILE.read_text()  # The answer can be traced in the log.


@pytest.mark.parametrize("question", ["", "  ", "x" * 301])
def test_empty_or_long_questions_are_refused(client: TestClient, question: str) -> None:
    assert client.post("/ask", json={"question": question}).status_code == 422


def test_model_problem_is_reported_as_unavailable(client: TestClient, model: FakeModel) -> None:
    model.broken = True
    reply = client.post("/ask", json={"question": "Any question"})
    assert reply.status_code == 503
    assert reply.json()["status"] == "unavailable"


def test_key_is_required_when_one_is_set(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APP_API_KEY", "right-key")
    question = {"question": "Any question"}
    assert client.post("/ask", json=question).status_code == 401
    assert client.post("/ask", json=question, headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.post("/ask", json=question, headers={"X-API-Key": "right-key"}).status_code == 200
    assert client.get("/health").status_code == 200  # The health check stays open.


def test_too_many_questions_are_refused(client: TestClient) -> None:
    question = {"question": "Any question"}
    codes = [client.post("/ask", json=question).status_code for _ in range(6)]
    assert codes == [200] * MAX_QUESTIONS_PER_MINUTE + [429]


def test_limiter_allows_questions_again_after_a_minute() -> None:
    now = 0.0
    limiter = RateLimiter(1, clock=lambda: now)
    assert limiter.allow()
    assert not limiter.allow()
    now = 60.0
    assert limiter.allow()
