"""Check the model connection against a small local server, so no real key is needed."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from procurement import llm
from procurement.llm import ChatModel, ModelError, load_model


class FakeService(BaseHTTPRequestHandler):
    """Answers like a model service. Each test sets the status and the answer."""

    status = 200
    answer = "A purchase order is an order."
    last_request: dict = {}

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        FakeService.last_request = json.loads(body)
        reply = {
            "id": "1", "object": "chat.completion", "created": 0, "model": "fake",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": self.answer}}],
        }
        data = json.dumps(reply if self.status == 200 else {"error": {"message": "no"}}).encode()
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args: object) -> None:
        """Keep the test output quiet."""


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> Iterator[ChatModel]:
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(FakeService, "status", 200)
    monkeypatch.setattr(FakeService, "answer", "A purchase order is an order.")
    server = HTTPServer(("127.0.0.1", 0), FakeService)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield ChatModel(f"http://127.0.0.1:{server.server_port}/v1", "test-key", "test-model")
    server.shutdown()
    server.server_close()


@pytest.fixture
def clean_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ignore the developer's own .env file and settings."""
    monkeypatch.setattr(llm, "load_dotenv", lambda **_: None)
    for name in ("LLM_PROVIDER", "LLM_MODEL", "GROQ_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def test_model_gets_instructions_and_message(model: ChatModel) -> None:
    assert model.complete("Be brief.", "What is a PO?") == "A purchase order is an order."
    sent = FakeService.last_request
    assert sent["model"] == "test-model"
    assert [m["content"] for m in sent["messages"]] == ["Be brief.", "What is a PO?"]


@pytest.mark.parametrize(
    ("status", "message"), [(401, "key was refused"), (429, "limit"), (500, "error 500")]
)
def test_service_errors_become_clear_messages(
    model: ChatModel, monkeypatch: pytest.MonkeyPatch, status: int, message: str
) -> None:
    monkeypatch.setattr(FakeService, "status", status)
    with pytest.raises(ModelError, match=message):
        model.complete("a", "b")


def test_empty_answer_is_an_error(model: ChatModel, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(FakeService, "answer", "")
    with pytest.raises(ModelError, match="empty"):
        model.complete("a", "b")


def test_special_spaces_become_normal(model: ChatModel, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(FakeService, "answer", "There were\u202f105,066\u00a0orders.")
    assert model.complete("a", "b") == "There were 105,066 orders."


def test_missing_key_is_explained(clean_settings: None) -> None:
    with pytest.raises(ModelError, match="GROQ_API_KEY is missing"):
        load_model()


def test_model_can_be_switched_with_settings(
    clean_settings: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MODEL", "another-model")
    assert load_model().model == "another-model"


def test_unknown_provider_is_explained(
    clean_settings: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "nobody")
    with pytest.raises(ModelError, match="Unknown LLM_PROVIDER"):
        load_model()
