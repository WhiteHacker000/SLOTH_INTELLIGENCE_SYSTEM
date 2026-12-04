import hashlib
import hmac
from collections.abc import Callable
from typing import Any

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.github_app.activity import ACTIVITY_EVENTS, on_activity
from app.github_app.auth import AppAuthFailed
from app.github_app.context import AppContext
from app.github_app.installs import on_installation, on_installation_repositories
from app.github_app.pr_comments import on_pull_request
from app.models import WebhookDelivery

# Each event's handler returns a short status for the delivery log on GitHub.
Handler = Callable[[Session, dict[str, Any], AppContext], str]
HANDLERS: dict[str, Handler] = {
    "ping": lambda session, payload, ctx: "pong",
    "installation": on_installation,
    "installation_repositories": on_installation_repositories,
    **{event: on_activity for event in ACTIVITY_EVENTS},
    "pull_request": on_pull_request,
}


def signature_valid(secret: str, body: bytes | bytearray, header: str | None) -> bool:
    """Checks GitHub's X-Hub-Signature-256 header against the raw body."""
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


def first_delivery(session: Session, delivery_id: str, event: str) -> bool:
    """Records a delivery. False if it was seen before, as on a redelivery."""
    inserted = session.execute(
        insert(WebhookDelivery)
        .values(id=delivery_id, event=event)
        .on_conflict_do_nothing(index_elements=["id"])
        .returning(WebhookDelivery.id)
    ).first()
    return inserted is not None


def handle(
    session: Session,
    delivery_id: str,
    event: str,
    payload: dict[str, Any],
    ctx: AppContext,
) -> str:
    """Runs the event's handler once per delivery.

    If GitHub cannot be reached, the delivery is not recorded and AppAuthFailed
    is raised, so redelivering it runs it again.
    """
    if not first_delivery(session, delivery_id, event):
        return "duplicate"
    handler = HANDLERS.get(event)
    try:
        status = handler(session, payload, ctx) if handler else "ignored"
    except AppAuthFailed:
        session.rollback()
        session.execute(
            delete(WebhookDelivery).where(WebhookDelivery.id == delivery_id)
        )
        session.commit()
        raise
    session.commit()
    return status
