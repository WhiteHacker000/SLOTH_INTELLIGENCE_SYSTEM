from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import sessions
from app.db import crud
from app.models import Job, JobKind, JobStatus, UserSession, WebhookDelivery
from app.services import worker
from app.services.housekeeping import KEEP, clean_up, redeliver_failed

NOW = datetime(2026, 12, 4, 12, tzinfo=UTC)
OLD = NOW - KEEP - timedelta(days=1)


def count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model))


def test_clean_up_keeps_only_what_is_still_needed(db_session: Session) -> None:
    user = sessions.save_user(db_session, github_id=1, login="octo", avatar_url=None)
    for expires in (NOW - timedelta(hours=1), NOW + timedelta(hours=1)):
        db_session.add(
            UserSession(
                token_hash=str(expires),
                user_id=user.id,
                github_token="x",
                expires_at=expires,
            )
        )
    db_session.add_all(
        [
            WebhookDelivery(id="old", event="ping", received_at=OLD),
            WebhookDelivery(id="new", event="ping", received_at=NOW),
        ]
    )
    repo = crud.create_repository(db_session, full_name="a/b", html_url="u")
    for status, finished in [
        (JobStatus.DONE, OLD),
        (JobStatus.FAILED, OLD),
        (JobStatus.DONE, NOW),
        (JobStatus.QUEUED, None),
    ]:
        db_session.add(
            Job(
                kind=JobKind.SYNC,
                repository_id=repo.id,
                status=status,
                finished_at=finished,
            )
        )
    db_session.flush()

    deleted = clean_up(db_session, NOW)

    assert deleted == {"sessions": 1, "deliveries": 1, "jobs": 2}
    assert (
        count(db_session, UserSession),
        count(db_session, WebhookDelivery),
        count(db_session, Job),
    ) == (1, 1, 2)


class FakeAppAuth:
    def __init__(self, deliveries: list[dict[str, Any]]) -> None:
        self.deliveries, self.resent = deliveries, []

    def app_request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        request = httpx.Request(method, f"https://api.github.com{path}")
        if method == "GET":
            return httpx.Response(200, json=self.deliveries, request=request)
        self.resent.append(path)
        return httpx.Response(202, request=request)


def attempt(
    id: int, guid: str, status: int, minutes_ago: int = 5, redelivery: bool = False
) -> dict:
    when = (NOW - timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")
    return {
        "id": id,
        "guid": guid,
        "status_code": status,
        "delivered_at": when,
        "redelivery": redelivery,
    }


def test_only_server_failures_are_redelivered_once(db_session: Session) -> None:
    db_session.add(WebhookDelivery(id="handled", event="ping"))
    db_session.flush()
    app = FakeAppAuth(
        [
            attempt(1, "outage", 503),
            attempt(2, "timeout", 0, minutes_ago=10),
            attempt(3, "timeout", 0),
            attempt(4, "ok", 200),
            attempt(5, "forged", 401),
            attempt(6, "tried", 503, minutes_ago=20),
            attempt(7, "tried", 503, redelivery=True),
            attempt(8, "handled", 0),
            attempt(9, "too-old", 503, minutes_ago=600),
            attempt(10, "recovered", 503, minutes_ago=9),
            attempt(11, "recovered", 200),
        ]
    )

    resent = redeliver_failed(db_session, app, since=NOW - timedelta(hours=2))  # type: ignore[arg-type]

    assert resent == 2
    assert app.resent == [
        "/app/hook/deliveries/1/attempts",
        "/app/hook/deliveries/3/attempts",
    ]


def test_hourly_run_cleans_up_without_the_app(db_session: Session, monkeypatch) -> None:
    db_session.add(WebhookDelivery(id="old", event="ping", received_at=OLD))
    db_session.commit = db_session.flush  # keep the test's rollback working
    monkeypatch.setattr(worker, "get_app_auth", lambda settings: None)

    worker.run_housekeeping(lambda: nullcontext(db_session))

    assert count(db_session, WebhookDelivery) == 0
