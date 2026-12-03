from typing import Any

from sqlalchemy.orm import Session

from app.db import crud
from app.github_app.context import AppContext
from app.models import JobKind, SyncStatus
from app.services import jobs

# Events that change the discussions SilS imports.
ACTIVITY_EVENTS = (
    "issues",
    "issue_comment",
    "pull_request",
    "pull_request_review",
    "pull_request_review_comment",
)


def on_activity(session: Session, payload: dict[str, Any], ctx: AppContext) -> str:
    """Queues an update sync for an installed repository that changed.

    Events that arrive while a sync is waiting share it, so a burst of
    comments costs one sync.
    """
    full_name = payload.get("repository", {}).get("full_name")
    repository = crud.get_repository_by_full_name(session, full_name or "")
    if repository is None or repository.installation_id is None:
        return "not installed"
    if ctx.app_auth is None:
        return "app not configured"
    token = ctx.app_auth.installation_token(repository.installation_id)
    job = jobs.enqueue(
        session, JobKind.SYNC, repository.id, None, token, while_running=True
    )
    if job is None:
        return "sync already queued"
    repository.sync_status = SyncStatus.RUNNING
    return "sync queued"
