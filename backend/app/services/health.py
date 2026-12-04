"""Checks behind /health/ready: what works right now, and what the queue holds."""

from collections.abc import Callable
from dataclasses import dataclass
from importlib.util import find_spec

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models import Job, JobStatus
from app.services import worker


def database_ok(session: Session) -> bool:
    try:
        session.execute(text("SELECT 1"))
        return True
    except SQLAlchemyError:
        session.rollback()
        return False


def queue_depth(session: Session) -> dict[str, int]:
    """Jobs waiting to run, by kind."""
    rows = session.execute(
        select(Job.kind, func.count())
        .where(Job.status == JobStatus.QUEUED)
        .group_by(Job.kind)
    )
    return {str(kind): count for kind, count in rows}


def ollama_status(
    settings: Settings, transport: httpx.BaseTransport | None = None
) -> str:
    try:
        with httpx.Client(
            base_url=settings.ollama_base_url, timeout=2, transport=transport
        ) as client:
            models = client.get("/api/tags").raise_for_status().json()["models"]
    except (httpx.HTTPError, KeyError, ValueError):
        return "unreachable"
    names = {m.get("name") for m in models}
    return "ok" if settings.gemma_model in names else "model missing"


def embeddings_status() -> str:
    return "ok" if find_spec("sentence_transformers") else "not installed"


@dataclass
class Checks:
    """The checks that reach outside the database, replaceable in tests."""

    ollama: Callable[[], str]
    embeddings: Callable[[], str]
    worker: Callable[[], str]


def get_checks() -> Checks:
    settings = get_settings()
    return Checks(
        ollama=lambda: ollama_status(settings),
        embeddings=embeddings_status,
        worker=lambda: worker.worker_status(settings.run_job_worker),
    )
