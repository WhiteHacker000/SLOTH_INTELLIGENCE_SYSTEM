from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import crud
from app.github_app.activity import on_activity
from app.github_app.context import AppContext
from app.models import Job, JobKind, Repository, SyncStatus
from app.services import jobs


class FakeAppAuth:
    def installation_token(self, installation_id: int) -> str:
        return f"ghs_{installation_id}"


@pytest.fixture
def ctx() -> AppContext:
    return AppContext(FakeAppAuth(), None, None)  # type: ignore[arg-type]


def add_repo(session: Session, installation_id: int | None = 7) -> Repository:
    return crud.create_repository(
        session,
        full_name="octo/repo",
        github_id=1,
        html_url="https://github.com/octo/repo",
        installation_id=installation_id,
    )


def event() -> dict[str, Any]:
    return {"action": "created", "repository": {"full_name": "octo/repo"}}


def queued(session: Session) -> int:
    return session.scalar(
        select(func.count()).select_from(Job).where(Job.kind == JobKind.SYNC)
    )


def test_a_change_queues_one_sync_for_a_burst(
    db_session: Session, ctx: AppContext
) -> None:
    repository = add_repo(db_session)

    assert on_activity(db_session, event(), ctx) == "sync queued"
    assert on_activity(db_session, event(), ctx) == "sync already queued"
    assert queued(db_session) == 1
    assert repository.sync_status == SyncStatus.RUNNING


def test_a_change_during_a_running_sync_gets_another(
    db_session: Session, ctx: AppContext
) -> None:
    add_repo(db_session)
    on_activity(db_session, event(), ctx)
    jobs.claim_next(db_session, JobKind.SYNC)  # the worker starts it

    assert on_activity(db_session, event(), ctx) == "sync queued"
    assert queued(db_session) == 2


def test_repos_without_the_app_are_left_alone(
    db_session: Session, ctx: AppContext
) -> None:
    add_repo(db_session, installation_id=None)

    assert on_activity(db_session, event(), ctx) == "not installed"
    assert queued(db_session) == 0


def test_unknown_repos_are_left_alone(db_session: Session, ctx: AppContext) -> None:
    assert on_activity(db_session, event(), ctx) == "not installed"
