"""Runs queued syncs and extractions in background threads, one per kind."""

import logging
import threading
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import Connection, Engine, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import log_context
from app.core.metrics import JOB_SECONDS, JOBS
from app.db.session import SessionLocal
from app.github_app.auth import get_app_auth
from app.models import Job, JobKind, JobStatus
from app.services import housekeeping, jobs
from app.services.decisions import run_extraction
from app.services.repositories import run_sync

logger = logging.getLogger(__name__)

POLL_SECONDS = 2.0
HOUSEKEEPING_SECONDS = 3600
# A PostgreSQL advisory lock the worker process holds while it runs, so the
# API can tell from the database whether it is up.
WORKER_LOCK = 4051001
Handler = Callable[[Job, str | None], None]
SessionFactory = Callable[[], AbstractContextManager[Session]]


def _sync(job: Job, token: str | None) -> None:
    run_sync(job.repository_id, token)


def _extract(job: Job, _: str | None) -> None:
    run_extraction([UUID(i) for i in job.payload["discussion_ids"]])


HANDLERS: dict[JobKind, Handler] = {JobKind.SYNC: _sync, JobKind.EXTRACT: _extract}
_threads: list[threading.Thread] = []
OUTCOMES = {JobStatus.QUEUED: "retry", JobStatus.FAILED: "failed"}


def queue_sync(
    repository_id: UUID, token: str | None, user_id: UUID | None = None
) -> None:
    payload = {"user_id": str(user_id)} if user_id else None
    with SessionLocal() as session:
        jobs.enqueue(session, JobKind.SYNC, repository_id, payload, token)
        session.commit()


def queue_extraction(repository_id: UUID, discussion_ids: list[UUID]) -> None:
    payload = {"discussion_ids": [str(i) for i in discussion_ids]}
    with SessionLocal() as session:
        jobs.enqueue(session, JobKind.EXTRACT, repository_id, payload)
        session.commit()


def run_next_job(
    kind: JobKind,
    session_factory: SessionFactory = SessionLocal,
    handlers: dict[JobKind, Handler] = HANDLERS,
) -> bool:
    """Run one due job of this kind. Returns False if there was nothing to do."""
    with session_factory() as session:
        job = jobs.claim_next(session, kind)
        if job is None:
            return False
        session.commit()
        error = None
        start = time.perf_counter()
        with log_context(job_id=job.id, job_kind=job.kind):
            try:
                handlers[job.kind](job, jobs.token_for(job))
            except Exception as exc:
                logger.exception("Job %s (%s) failed", job.id, job.kind)
                error = str(exc) or type(exc).__name__
            jobs.finish(session, job, error)
        session.commit()
        JOB_SECONDS.labels(job.kind).observe(time.perf_counter() - start)
        JOBS.labels(job.kind, OUTCOMES.get(job.status, "done")).inc()
    return True


def _work(kind: JobKind, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            busy = run_next_job(kind)
        except Exception:
            logger.exception("Job worker hit an error; retrying shortly")
            busy = False
        if not busy:
            stop.wait(POLL_SECONDS)


def run_housekeeping(session_factory: SessionFactory = SessionLocal) -> None:
    now = datetime.now(UTC)
    with session_factory() as session:
        deleted = housekeeping.clean_up(session, now)
        session.commit()
        logger.info("Housekeeping deleted %s", deleted)
        app_auth = get_app_auth(get_settings())
        if app_auth is not None:
            # Looks back two runs, so a late run misses nothing; each failed
            # delivery is still resent only once.
            since = now - timedelta(seconds=2 * HOUSEKEEPING_SECONDS)
            count = housekeeping.redeliver_failed(session, app_auth, since)
            logger.info("Asked GitHub to redeliver %d failed webhooks", count)


def _housekeep(stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            run_housekeeping()
        except Exception:
            logger.exception("Housekeeping failed; trying again next hour")
        stop.wait(HOUSEKEEPING_SECONDS)


def start_worker() -> threading.Event:
    """Start one worker thread per job kind. Set the returned event to stop them.

    Separate threads keep a quick sync from waiting behind a long extraction.
    """
    try:
        with SessionLocal() as session:
            if recovered := jobs.recover_interrupted(session):
                logger.info("Requeued %d jobs cut off by a restart", recovered)
            session.commit()
    except Exception:
        logger.exception("Could not requeue interrupted jobs")
    stop = threading.Event()
    _threads.clear()
    targets = [(_work, (kind, stop), f"{kind}-worker") for kind in JobKind]
    targets.append((_housekeep, (stop,), "housekeeping"))
    for target, args, name in targets:
        thread = threading.Thread(target=target, args=args, name=name, daemon=True)
        thread.start()
        _threads.append(thread)
    return stop


def threads_alive() -> bool:
    return bool(_threads) and all(t.is_alive() for t in _threads)


def hold_worker_lock(engine: Engine) -> Connection:
    """Take the lock on a connection kept open for as long as the worker runs."""
    connection = engine.connect()
    # Out of the pool, so closing it really ends the session and its lock.
    connection.detach()
    held = connection.scalar(
        text("SELECT pg_try_advisory_lock(:key)"), {"key": WORKER_LOCK}
    )
    connection.commit()
    if not held:
        logger.warning("Another worker is already running; this one helps it")
    return connection


def worker_running(session: Session) -> bool:
    # A bigint key shows up in pg_locks as classid (high half) and objid.
    return bool(
        session.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory'"
                " AND classid = 0 AND objid::bigint = :key AND objsubid = 1"
                " AND granted AND database = (SELECT oid FROM pg_database"
                " WHERE datname = current_database()))"
            ),
            {"key": WORKER_LOCK},
        )
    )


def worker_status(
    in_process: bool, session_factory: SessionFactory = SessionLocal
) -> str:
    """'running', or 'stopped' if a thread died or the worker process is down.

    Threads and the lock are checked rather than a heartbeat, since one
    extraction can keep a thread busy for minutes.
    """
    if in_process:
        return "running" if threads_alive() else "stopped"
    with session_factory() as session:
        return "running" if worker_running(session) else "stopped"
