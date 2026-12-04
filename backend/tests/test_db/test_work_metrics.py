from contextlib import nullcontext

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.metrics import QueueCollector
from app.db import crud
from app.models import JobKind
from app.services import decisions, jobs
from tests.test_core.test_metrics import value
from tests.test_db.test_extraction import FlakyModel, make_pr, use_model
from tests.test_db.test_webhooks_api import URL, client, headers  # noqa: F401


def test_queued_jobs_are_counted_when_scraped(db_session: Session) -> None:
    repo = crud.create_repository(db_session, full_name="a/b", html_url="u")
    jobs.enqueue(db_session, JobKind.SYNC, repo.id)

    [family] = QueueCollector(lambda: nullcontext(db_session)).collect()

    counts = {s.labels["kind"]: s.value for s in family.samples}
    assert counts == {"sync": 1, "extract": 0}


def test_webhook_deliveries_are_counted_by_result(client: TestClient) -> None:  # noqa: F811
    def count(event: str, result: str) -> float:
        return value("sils_webhook_deliveries_total", event=event, result=result)

    before = (
        count("ping", "handled"),
        count("ping", "duplicate"),
        count("other", "ignored"),
    )
    forged = count("unknown", "invalid_signature")

    client.post(URL, content=b"{}", headers=headers(b"{}"))
    client.post(URL, content=b"{}", headers=headers(b"{}"))
    client.post(
        URL, content=b"{}", headers=headers(b"{}", event="star", delivery="d-2")
    )
    client.post(URL, content=b"{}", headers=headers(b"[]", delivery="d-3"))

    after = (
        count("ping", "handled"),
        count("ping", "duplicate"),
        count("other", "ignored"),
    )
    assert after == tuple(n + 1 for n in before)
    assert count("unknown", "invalid_signature") == forged + 1


def test_extraction_time_is_recorded_per_thread(
    db_session: Session, monkeypatch
) -> None:
    pr = make_pr(db_session)
    use_model(monkeypatch, db_session, FlakyModel())
    labels = ("extracted", "skipped")
    before = sum(
        value("sils_extraction_thread_seconds_count", outcome=o) for o in labels
    )

    decisions.run_extraction([pr.id])

    after = sum(
        value("sils_extraction_thread_seconds_count", outcome=o) for o in labels
    )
    assert after == before + 1
