"""A small job queue in PostgreSQL, so background work survives restarts."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import String, cast, func, select
from sqlalchemy.orm import Session, aliased

from app.auth.crypto import TokenCipher
from app.core.config import get_settings
from app.models import Job, JobKind, JobStatus, Repository

MAX_ATTEMPTS = 3
RETRY_DELAY = timedelta(seconds=30)
ACTIVE = (JobStatus.QUEUED, JobStatus.RUNNING)

# Without TOKEN_ENCRYPTION_KEY, pasted tokens stay in this process's memory,
# which only reaches a worker running in the same process.
_tokens: dict[UUID, str] = {}


def _cipher() -> TokenCipher | None:
    key = get_settings().token_encryption_key
    return TokenCipher(key.get_secret_value()) if key else None


def enqueue(
    session: Session,
    kind: JobKind,
    repository_id: UUID,
    payload: dict[str, Any] | None = None,
    token: str | None = None,
    while_running: bool = False,
) -> Job | None:
    """Queue a job, or return None if one of this kind is already active.

    With while_running, only a queued job counts, so a change made during a
    running sync still gets a sync after it.
    """
    statuses = (JobStatus.QUEUED,) if while_running else ACTIVE
    if has_active(session, repository_id, kind, statuses):
        return None
    job = Job(kind=kind, repository_id=repository_id, payload=payload or {})
    session.add(job)
    session.flush()
    if token and (cipher := _cipher()):
        job.encrypted_token = cipher.encrypt(token)
    elif token:
        _tokens[job.id] = token
    return job


def has_active(
    session: Session,
    repository_id: UUID,
    kind: JobKind,
    statuses: tuple[JobStatus, ...] = ACTIVE,
) -> bool:
    return (
        session.scalar(
            select(Job.id).where(
                Job.repository_id == repository_id,
                Job.kind == kind,
                Job.status.in_(statuses),
            )
        )
        is not None
    )


def syncs_started_by(session: Session, user_id: UUID, since: datetime) -> list[Job]:
    """Syncs a user queued since a time, for per-user limits."""
    return list(
        session.scalars(
            select(Job).where(
                Job.kind == JobKind.SYNC,
                Job.payload["user_id"].astext == str(user_id),
                Job.created_at >= since,
            )
        )
    )


def _owner(repository: type[Repository]) -> Any:
    """Who a repository's jobs belong to: its App installation, or itself."""
    return func.coalesce(
        cast(repository.installation_id, String), cast(repository.id, String)
    )


def claim_next(session: Session, kind: JobKind) -> Job | None:
    """Take a due job of this kind, skipping rows another worker holds.

    Owners take turns: the job goes to the installation (or repository
    without one) whose last job of this kind started longest ago, so one big
    repository cannot hold up everyone else. Ties go to the oldest job.
    """
    earlier, earlier_repo = aliased(Job), aliased(Repository)
    last_started = (
        select(func.max(earlier.started_at))
        .join(earlier_repo, earlier_repo.id == earlier.repository_id)
        .where(earlier.kind == kind, _owner(earlier_repo) == _owner(Repository))
        .scalar_subquery()
    )
    job = session.scalars(
        select(Job)
        .join(Repository, Repository.id == Job.repository_id)
        .where(
            Job.kind == kind,
            Job.status == JobStatus.QUEUED,
            Job.run_after <= datetime.now(UTC),
        )
        .order_by(last_started.asc().nulls_first(), Job.created_at)
        .limit(1)
        .with_for_update(skip_locked=True, of=Job)
    ).first()
    if job is not None:
        job.status = JobStatus.RUNNING
        job.attempts += 1
        job.started_at = datetime.now(UTC)
    return job


def token_for(job: Job) -> str | None:
    if job.encrypted_token and (cipher := _cipher()):
        return cipher.decrypt(job.encrypted_token)
    return _tokens.get(job.id)


def finish(session: Session, job: Job, error: str | None = None) -> None:
    """Mark a job done, or queue it again after a delay until attempts run out."""
    now = datetime.now(UTC)
    job.last_error = error
    if error is not None and job.attempts < MAX_ATTEMPTS:
        job.status = JobStatus.QUEUED
        job.run_after = now + RETRY_DELAY * job.attempts
        return
    job.status = JobStatus.FAILED if error is not None else JobStatus.DONE
    job.finished_at = now
    job.encrypted_token = None
    _tokens.pop(job.id, None)


def recover_interrupted(session: Session) -> int:
    """Put jobs left running by a crash or restart back in the queue.

    A restart is not the job's fault, so it does not use up an attempt.
    """
    stuck = list(session.scalars(select(Job).where(Job.status == JobStatus.RUNNING)))
    for job in stuck:
        job.status = JobStatus.QUEUED
        job.attempts -= 1
        job.last_error = "Interrupted by a server restart"
        job.run_after = datetime.now(UTC)
    return len(stuck)
