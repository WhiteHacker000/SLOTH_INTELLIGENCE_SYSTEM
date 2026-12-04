"""Hourly upkeep: delete what is no longer needed, retry failed webhooks."""

import logging
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.github_app.auth import AppAuth
from app.models import Job, JobStatus, UserSession, WebhookDelivery

logger = logging.getLogger(__name__)

KEEP = timedelta(days=30)


def clean_up(session: Session, now: datetime) -> dict[str, int]:
    """Delete expired sessions, and delivery IDs and finished jobs past KEEP."""
    deleted = {
        "sessions": delete(UserSession).where(UserSession.expires_at < now),
        "deliveries": delete(WebhookDelivery).where(
            WebhookDelivery.received_at < now - KEEP
        ),
        "jobs": delete(Job).where(
            Job.status.in_((JobStatus.DONE, JobStatus.FAILED)),
            Job.finished_at < now - KEEP,
        ),
    }
    return {name: session.execute(query).rowcount for name, query in deleted.items()}


def redeliver_failed(session: Session, app_auth: AppAuth, since: datetime) -> int:
    """Ask GitHub to resend deliveries our server failed to take since `since`.

    Only server errors and timeouts are retried, since a 4xx (such as a bad
    signature) would fail again. Each delivery is redelivered at most once.
    """
    response = app_auth.app_request(
        "GET", "/app/hook/deliveries", params={"per_page": 100}
    )
    response.raise_for_status()
    attempts: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for attempt in response.json():
        attempts[attempt["guid"]].append(attempt)
    handled = set(
        session.scalars(
            select(WebhookDelivery.id).where(WebhookDelivery.id.in_(attempts))
        )
    )
    redelivered = 0
    for guid, tries in attempts.items():
        latest = max(tries, key=lambda t: t["delivered_at"])
        if (
            guid in handled
            or datetime.fromisoformat(latest["delivered_at"]) < since
            or any(t["redelivery"] for t in tries)
            or not all(_server_failed(t["status_code"]) for t in tries)
        ):
            continue
        app_auth.app_request(
            "POST", f"/app/hook/deliveries/{latest['id']}/attempts"
        ).raise_for_status()
        redelivered += 1
    return redelivered


def _server_failed(status_code: int) -> bool:
    # GitHub reports 0 when it could not connect or the request timed out.
    return status_code == 0 or status_code >= 500
