import json
from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.logging import log_context
from app.core.metrics import WEBHOOKS
from app.db.session import get_session
from app.embeddings.embedder import Embedder, get_embedder
from app.github_app import webhooks
from app.github_app.auth import AppAuthFailed, get_app_auth
from app.github_app.context import AppContext
from app.github_app.pr_comments import github_write
from app.ingestion.github_client import create_github_client
from app.services import worker

router = APIRouter(tags=["webhooks"])
MAX_WEBHOOK_BODY_BYTES = 25 * 1024 * 1024


@lru_cache
def _embedder() -> Embedder:
    # One model for all webhooks; it loads on the first pull request.
    return get_embedder()


async def _read_webhook_body(request: Request) -> bytearray:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            declared_length = int(content_length)
        except ValueError:
            raise HTTPException(400, "Invalid Content-Length") from None
        if declared_length < 0:
            raise HTTPException(400, "Invalid Content-Length")
        if declared_length > MAX_WEBHOOK_BODY_BYTES:
            raise HTTPException(413, "Webhook payload is too large")

    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_WEBHOOK_BODY_BYTES:
            raise HTTPException(413, "Webhook payload is too large")
        body.extend(chunk)
    return body


def get_app_context(
    settings: Annotated[Settings, Depends(get_settings)],
) -> AppContext:
    return AppContext(
        get_app_auth(settings),
        create_github_client,
        worker.queue_sync,
        _embedder(),
        github_write,
    )


@router.post("/webhooks/github")
async def github_webhook(
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    settings: Annotated[Settings, Depends(get_settings)],
    ctx: Annotated[AppContext, Depends(get_app_context)],
    event: Annotated[str, Header(alias="X-GitHub-Event")],
    delivery_id: Annotated[str, Header(alias="X-GitHub-Delivery", max_length=64)],
    signature: Annotated[str | None, Header(alias="X-Hub-Signature-256")] = None,
) -> dict[str, str]:
    """Receives events from the SilS GitHub App."""
    if settings.github_webhook_secret is None:
        raise HTTPException(503, "Webhooks are not set up on this server")
    body = await _read_webhook_body(request)
    secret = settings.github_webhook_secret.get_secret_value()
    if not webhooks.signature_valid(secret, body, signature):
        WEBHOOKS.labels("unknown", "invalid_signature").inc()
        raise HTTPException(401, "Invalid signature")
    label = event if event in webhooks.HANDLERS else "other"
    try:
        payload = json.loads(body)
    except ValueError:
        raise HTTPException(400, "Body is not JSON") from None
    # Handlers call GitHub, so keep them off the event loop.
    try:
        with log_context(delivery_id=delivery_id, event=event):
            status = await run_in_threadpool(
                webhooks.handle, session, delivery_id, event, payload, ctx
            )
    except AppAuthFailed as error:
        WEBHOOKS.labels(label, "retry_later").inc()
        raise HTTPException(503, f"{error}. Redeliver this event later.") from None
    WEBHOOKS.labels(
        label, status if status in ("duplicate", "ignored") else "handled"
    ).inc()
    return {"status": status}
