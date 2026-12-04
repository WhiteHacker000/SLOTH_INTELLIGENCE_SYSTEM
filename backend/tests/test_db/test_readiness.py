from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db import crud
from app.db.session import get_session
from app.main import app
from app.models import JobKind
from app.services import jobs
from app.services.health import get_checks
from tests.test_api.test_health import fake_checks


def ready(session: Session, **checks: str) -> Any:
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_checks] = lambda: fake_checks(**checks)
    try:
        return TestClient(app).get("/api/v1/health/ready")
    finally:
        app.dependency_overrides.clear()


def test_ready_when_everything_works(db_session: Session) -> None:
    response = ready(db_session)

    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_a_worker_run_elsewhere_still_counts_as_ready(db_session: Session) -> None:
    assert ready(db_session, worker="off").json()["status"] == "ready"


def test_degraded_but_up_when_ollama_is_down(db_session: Session) -> None:
    response = ready(db_session, ollama="unreachable")

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["checks"]["ollama"] == "unreachable"


def test_reports_queued_jobs_by_kind(db_session: Session) -> None:
    for name in ("a/b", "c/d"):
        repo = crud.create_repository(db_session, full_name=name, html_url="u")
        jobs.enqueue(db_session, JobKind.SYNC, repo.id)
    jobs.enqueue(db_session, JobKind.EXTRACT, repo.id)

    assert ready(db_session).json()["queue"] == {"sync": 2, "extract": 1}
