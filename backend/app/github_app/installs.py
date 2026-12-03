import logging
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.github_app.auth import AppAuthFailed
from app.github_app.context import AppContext
from app.ingestion.github_client import GitHubError
from app.models import Repository, SyncStatus
from app.services import repositories as service

logger = logging.getLogger(__name__)


def on_installation(session: Session, payload: dict[str, Any], ctx: AppContext) -> str:
    """The App was installed on, or removed from, an account."""
    installation_id = payload["installation"]["id"]
    action = payload.get("action")
    if action == "created":
        return _add(session, ctx, installation_id, payload.get("repositories") or [])
    if action == "deleted":
        _remove(session, installation_id)
        if ctx.app_auth:
            ctx.app_auth.forget(installation_id)
        return "uninstalled"
    return "ignored"


def on_installation_repositories(
    session: Session, payload: dict[str, Any], ctx: AppContext
) -> str:
    """Repositories were added to or removed from an installation."""
    installation_id = payload["installation"]["id"]
    removed = [r["full_name"] for r in payload.get("repositories_removed") or []]
    if removed:
        _remove(session, installation_id, removed)
    return _add(session, ctx, installation_id, payload.get("repositories_added") or [])


def _add(
    session: Session,
    ctx: AppContext,
    installation_id: int,
    repositories: list[dict[str, Any]],
) -> str:
    public = [r["full_name"] for r in repositories if not r.get("private")]
    if not public:
        return "no public repositories"
    if ctx.app_auth is None:
        return "app not configured"
    try:
        token = ctx.app_auth.installation_token(installation_id)
    except AppAuthFailed:
        logger.exception("No token for installation %s", installation_id)
        return "no installation token"
    imported = 0
    for full_name in public:
        try:
            # Installing is the maintainer's consent, so there is no size limit.
            with ctx.github_factory(token) as github:
                repository, _ = service.register_repository(session, github, full_name)
        except GitHubError:
            logger.exception("Could not import %s", full_name)
            continue
        repository.installation_id = installation_id
        repository.sync_status = SyncStatus.RUNNING
        session.commit()
        ctx.queue_sync(repository.id, token)
        imported += 1
    return f"imported {imported}"


def _remove(
    session: Session, installation_id: int, full_names: list[str] | None = None
) -> None:
    """Forget the installation. Imported data stays and can still be searched."""
    query = select(Repository.id).where(Repository.installation_id == installation_id)
    if full_names is not None:
        query = query.where(Repository.full_name.in_(full_names))
    session.execute(
        update(Repository).where(Repository.id.in_(query)).values(installation_id=None)
    )
