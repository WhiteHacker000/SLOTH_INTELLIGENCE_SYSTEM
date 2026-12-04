import threading
from collections.abc import Callable

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.session import get_session
from app.main import app
from app.services import worker
from app.services.health import Checks, get_checks, ollama_status

client = TestClient(app)


def test_health_endpoint_reports_process_status() -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def fake_checks(**overrides: str) -> Checks:
    values = {"ollama": "ok", "embeddings": "ok", "worker": "running", **overrides}
    return Checks(**{name: (lambda v=v: v) for name, v in values.items()})


def test_ready_is_unavailable_without_the_database() -> None:
    engine = create_engine("postgresql+psycopg://x@127.0.0.1:1/none")
    app.dependency_overrides[get_session] = lambda: Session(engine)
    app.dependency_overrides[get_checks] = lambda: fake_checks()
    try:
        response = client.get("/api/v1/health/ready")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json()["status"] == "unavailable"
    assert response.json()["checks"]["database"] == "unreachable"
    assert response.json()["queue"] == {}


def ollama(handler: Callable[[httpx.Request], httpx.Response]) -> str:
    return ollama_status(
        Settings(gemma_model="gemma3:4b"), httpx.MockTransport(handler)
    )


def test_ollama_check_finds_the_model() -> None:
    def tags(models: list[str]) -> Callable[[httpx.Request], httpx.Response]:
        return lambda _: httpx.Response(
            200, json={"models": [{"name": m} for m in models]}
        )

    assert ollama(tags(["gemma3:4b"])) == "ok"
    assert ollama(tags(["llama3"])) == "model missing"


def test_ollama_check_when_it_is_down() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    assert ollama(down) == "unreachable"
    assert ollama(lambda _: httpx.Response(500)) == "unreachable"


def test_worker_status(monkeypatch: pytest.MonkeyPatch) -> None:
    assert worker.worker_status(expected=False) == "off"
    monkeypatch.setattr(worker, "_threads", [])
    assert worker.worker_status(expected=True) == "stopped"
    monkeypatch.setattr(worker, "_threads", [threading.current_thread()])
    assert worker.worker_status(expected=True) == "running"
