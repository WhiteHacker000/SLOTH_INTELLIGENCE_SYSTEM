from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from app.db.session import get_session
from app.main import app
from app.models import JobKind, JobStatus
from app.services import worker


def value(name: str, **labels: str) -> float:
    return REGISTRY.get_sample_value(name, labels) or 0.0


def requests(route: str, status: str) -> float:
    return value("sils_http_requests_total", method="GET", route=route, status=status)


def test_requests_are_counted_by_route_template_not_by_id() -> None:
    client = TestClient(app)
    decisions = "/api/v1/repositories/{repository_id}/decisions"
    counted = [("/api/v1/health", "200"), ("unmatched", "404"), (decisions, "404")]
    before = [requests(*labels) for labels in counted]
    # No repository exists, without needing a database.
    app.dependency_overrides[get_session] = lambda: MagicMock(get=lambda *_: None)
    try:
        client.get("/api/v1/health")
        client.get("/no/such/page")
        for _ in range(2):
            client.get(f"/api/v1/repositories/{uuid4()}/decisions")
    finally:
        app.dependency_overrides.clear()

    after = [requests(*labels) for labels in counted]
    assert [a - b for a, b in zip(after, before, strict=True)] == [1, 1, 2]


def test_metrics_endpoint_serves_prometheus_text() -> None:
    response = TestClient(app).get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "sils_http_request_seconds_bucket" in response.text


def test_job_runs_are_counted_by_outcome() -> None:
    @contextmanager
    def session() -> Iterator[MagicMock]:
        yield MagicMock()

    def run(status: JobStatus) -> None:
        job = SimpleNamespace(
            id="j", kind=JobKind.EXTRACT, status=status, encrypted_token=None
        )
        with (
            patch.object(worker.jobs, "claim_next", return_value=job),
            patch.object(worker.jobs, "finish"),
        ):
            worker.run_next_job(JobKind.EXTRACT, session, {JobKind.EXTRACT: print})

    def runs(outcome: str) -> float:
        return value("sils_jobs_total", kind="extract", outcome=outcome)

    before = runs("done"), runs("retry")
    run(JobStatus.DONE)
    run(JobStatus.QUEUED)

    assert (runs("done"), runs("retry")) == (before[0] + 1, before[1] + 1)
    assert value("sils_job_seconds_count", kind="extract") >= 2
