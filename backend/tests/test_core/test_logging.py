import io
import json
import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.core.logging import configure_logging, log_context
from app.main import app
from app.models import JobKind, JobStatus
from app.services import worker


def test_configure_logging_applies_level_case_insensitively() -> None:
    configure_logging("debug")

    assert logging.getLogger().level == logging.DEBUG

    configure_logging("WARNING")

    assert logging.getLogger().level == logging.WARNING


def test_model_downloads_log_only_problems() -> None:
    configure_logging("INFO")

    assert not logging.getLogger("huggingface_hub.utils").isEnabledFor(logging.INFO)
    assert not logging.getLogger("httpx2").isEnabledFor(logging.INFO)
    assert logging.getLogger("httpx2").isEnabledFor(logging.WARNING)


@pytest.fixture
def json_logs() -> Iterator[Callable[[], list[dict]]]:
    stream = io.StringIO()
    configure_logging("INFO", "json", stream)
    yield lambda: [json.loads(line) for line in stream.getvalue().splitlines()]
    configure_logging("INFO")


def test_json_lines_carry_context_and_errors(json_logs: Callable) -> None:
    with log_context(job_id="j1"):
        try:
            raise ValueError("boom")
        except ValueError:
            logging.getLogger("app.test").exception("Job failed")

    [line] = json_logs()
    assert line["message"] == "Job failed" and line["level"] == "ERROR"
    assert line["job_id"] == "j1" and "ValueError: boom" in line["error"]


def test_text_lines_end_with_context() -> None:
    stream = io.StringIO()
    configure_logging("INFO", stream=stream)
    with log_context(delivery_id="d1"):
        logging.getLogger("app.test").info("handled")

    assert stream.getvalue().rstrip().endswith("handled delivery_id=d1")


def test_each_request_gets_an_id_and_one_log_line(json_logs: Callable) -> None:
    response = TestClient(app).get("/api/v1/health")

    request_id = response.headers["x-request-id"]
    [line] = [x for x in json_logs() if x["logger"] == "app.requests"]
    assert line["request_id"] == request_id
    assert (line["method"], line["path"], line["status"]) == (
        "GET",
        "/api/v1/health",
        200,
    )
    assert line["duration_ms"] >= 0


def test_a_safe_request_id_is_kept_and_others_replaced() -> None:
    client = TestClient(app)

    kept = client.get("/api/v1/health", headers={"X-Request-ID": "abc-123"})
    replaced = client.get("/api/v1/health", headers={"X-Request-ID": "bad\nid"})

    assert kept.headers["x-request-id"] == "abc-123"
    assert len(replaced.headers["x-request-id"]) == 32


def test_job_logs_name_the_job(json_logs: Callable) -> None:
    job = SimpleNamespace(
        id="job-1", kind=JobKind.SYNC, status=JobStatus.DONE, encrypted_token=None
    )

    @contextmanager
    def session() -> Iterator[MagicMock]:
        yield MagicMock()

    def handler(job: object, token: object) -> None:
        logging.getLogger("app.test").info("syncing")

    with (
        patch.object(worker.jobs, "claim_next", return_value=job),
        patch.object(worker.jobs, "finish"),
    ):
        worker.run_next_job(JobKind.SYNC, session, {JobKind.SYNC: handler})

    [line] = [x for x in json_logs() if x["message"] == "syncing"]
    assert (line["job_id"], line["job_kind"]) == ("job-1", "sync")
