from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db import crud
from app.models import JobKind, JobStatus, Repository
from app.services import jobs


def repo(session: Session, full_name: str = "a/b") -> Repository:
    return crud.create_repository(
        session, full_name=full_name, html_url=f"https://github.com/{full_name}"
    )


def test_only_one_active_job_per_kind_and_repository(db_session: Session) -> None:
    r = repo(db_session)

    first = jobs.enqueue(db_session, JobKind.SYNC, r.id)
    duplicate = jobs.enqueue(db_session, JobKind.SYNC, r.id)
    other_kind = jobs.enqueue(db_session, JobKind.EXTRACT, r.id, {"ids": []})

    assert first is not None and other_kind is not None
    assert duplicate is None
    assert jobs.has_active(db_session, r.id, JobKind.EXTRACT)


def test_claim_takes_the_oldest_due_job(db_session: Session) -> None:
    r = repo(db_session)
    later = jobs.enqueue(db_session, JobKind.SYNC, r.id)
    assert later is not None
    later.run_after = datetime.now(UTC) + timedelta(minutes=5)
    other = repo(db_session, "a/c")
    due = jobs.enqueue(db_session, JobKind.SYNC, other.id)
    extract = jobs.enqueue(db_session, JobKind.EXTRACT, r.id)

    claimed = jobs.claim_next(db_session, JobKind.SYNC)

    assert claimed is due
    assert claimed is not None
    assert claimed.status is JobStatus.RUNNING
    assert claimed.attempts == 1
    assert jobs.claim_next(db_session, JobKind.SYNC) is None
    assert jobs.claim_next(db_session, JobKind.EXTRACT) is extract


def test_failed_jobs_retry_later_then_give_up(db_session: Session) -> None:
    job = jobs.enqueue(db_session, JobKind.SYNC, repo(db_session).id)
    assert job is not None

    for attempt in range(1, jobs.MAX_ATTEMPTS + 1):
        job.run_after = datetime.now(UTC)
        assert jobs.claim_next(db_session, JobKind.SYNC) is job
        jobs.finish(db_session, job, "Ollama is not running")
        if attempt < jobs.MAX_ATTEMPTS:
            assert job.status is JobStatus.QUEUED
            assert job.run_after > datetime.now(UTC)

    assert job.status is JobStatus.FAILED
    assert job.last_error == "Ollama is not running"
    assert job.finished_at is not None


def use_key(monkeypatch: pytest.MonkeyPatch, key: str | None) -> None:
    settings = Settings(_env_file=None, token_encryption_key=key)
    monkeypatch.setattr(jobs, "get_settings", lambda: settings)


def test_pasted_token_is_stored_encrypted_until_the_job_ends(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_key(monkeypatch, Fernet.generate_key().decode())
    job = jobs.enqueue(db_session, JobKind.SYNC, repo(db_session).id, token="ghp_x")
    assert job is not None and job.encrypted_token is not None

    jobs._tokens.clear()  # as seen from a separate worker process
    assert jobs.token_for(job) == "ghp_x"
    assert "ghp_x" not in job.encrypted_token + str(job.payload)

    jobs.claim_next(db_session, JobKind.SYNC)
    jobs.finish(db_session, job)

    assert job.status is JobStatus.DONE
    assert job.encrypted_token is None
    assert jobs.token_for(job) is None


def test_without_a_key_the_token_stays_in_memory(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_key(monkeypatch, None)
    job = jobs.enqueue(db_session, JobKind.SYNC, repo(db_session).id, token="ghp_x")
    assert job is not None

    assert job.encrypted_token is None
    assert jobs.token_for(job) == "ghp_x"
    jobs.claim_next(db_session, JobKind.SYNC)
    jobs.finish(db_session, job)
    assert jobs.token_for(job) is None


def test_jobs_cut_off_by_a_restart_go_back_in_the_queue(db_session: Session) -> None:
    job = jobs.enqueue(db_session, JobKind.EXTRACT, repo(db_session).id)
    jobs.claim_next(db_session, JobKind.EXTRACT)

    assert jobs.recover_interrupted(db_session) == 1
    assert job is not None
    assert job.status is JobStatus.QUEUED
    assert job.attempts == 0
    assert job.last_error == "Interrupted by a server restart"
    assert jobs.claim_next(db_session, JobKind.EXTRACT) is job


def queue(session: Session, name: str, installation_id: int | None, kind=JobKind.SYNC):
    r = crud.create_repository(
        session, full_name=name, html_url="u", installation_id=installation_id
    )
    return jobs.enqueue(session, kind, r.id)


def claim_and_finish(session: Session, kind=JobKind.SYNC) -> str:
    job = jobs.claim_next(session, kind)
    assert job is not None
    jobs.finish(session, job)
    session.flush()
    return session.get(Repository, job.repository_id).full_name


def test_installations_take_turns(db_session: Session) -> None:
    for name in ("big/1", "big/2", "big/3"):
        queue(db_session, name, installation_id=1)
    queue(db_session, "small/1", installation_id=2)

    order = [claim_and_finish(db_session) for _ in range(4)]

    assert order == ["big/1", "small/1", "big/2", "big/3"]


def test_repositories_without_an_installation_take_turns_too(
    db_session: Session,
) -> None:
    queue(db_session, "a/served", installation_id=None)
    assert claim_and_finish(db_session) == "a/served"
    served = db_session.scalars(
        select(Repository).filter_by(full_name="a/served")
    ).one()
    jobs.enqueue(db_session, JobKind.SYNC, served.id)
    queue(db_session, "b/waiting", installation_id=None)

    assert claim_and_finish(db_session) == "b/waiting"


def test_turns_are_counted_per_kind(db_session: Session) -> None:
    queue(db_session, "big/1", installation_id=1, kind=JobKind.EXTRACT)
    claim_and_finish(db_session, JobKind.EXTRACT)
    queue(db_session, "big/2", installation_id=1)
    queue(db_session, "small/1", installation_id=2)

    # A recent extraction does not push the installation's syncs back.
    assert claim_and_finish(db_session) == "big/2"
