import json
import logging
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any, TextIO
from uuid import uuid4

from app.core.metrics import REQUEST_SECONDS, REQUESTS, route_label

LOG_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s%(context)s"

# IDs that tie log lines together: a request, a webhook delivery or a job.
_context: ContextVar[dict[str, str] | None] = ContextVar("log_context", default=None)
SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")

logger = logging.getLogger("app.requests")


@contextmanager
def log_context(**fields: Any) -> Iterator[None]:
    """Add fields to every log line written inside this block."""
    current = _context.get() or {}
    token = _context.set({**current, **{k: str(v) for k, v in fields.items()}})
    try:
        yield
    finally:
        _context.reset(token)


class ContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.fields = _context.get() or {}
        record.context = "".join(f" {k}={v}" for k, v in record.fields.items())
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line, for log collectors."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            **getattr(record, "fields", {}),
            **getattr(record, "extra_fields", {}),
        }
        if record.exc_info:
            entry["error"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def configure_logging(
    level: str, log_format: str = "text", stream: TextIO | None = None
) -> None:
    """Configure process-wide logging once at application startup."""
    handler = logging.StreamHandler(stream)
    handler.addFilter(ContextFilter())
    handler.setFormatter(
        JsonFormatter() if log_format == "json" else logging.Formatter(LOG_FORMAT)
    )
    logging.basicConfig(level=level.upper(), handlers=[handler], force=True)
    # Send uvicorn's logs through the same handler. Its access log would repeat
    # the line RequestLogMiddleware writes for each request.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    # Each model load logs a dozen Hugging Face file checks; keep only problems.
    for name in ("httpx2", "huggingface_hub", "sentence_transformers"):
        logging.getLogger(name).setLevel(logging.WARNING)


class RequestLogMiddleware:
    """Gives each request an ID (X-Request-ID) and logs one line when it ends."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        sent = dict(scope["headers"]).get(b"x-request-id", b"").decode("latin-1")
        request_id = sent if SAFE_REQUEST_ID.fullmatch(sent) else uuid4().hex
        status, start = 500, time.perf_counter()

        async def send_with_id(message: dict) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = [*message.get("headers", [])]
                headers.append((b"x-request-id", request_id.encode()))
                message = {**message, "headers": headers}
            await send(message)

        with log_context(request_id=request_id):
            try:
                await self.app(scope, receive, send_with_id)
            finally:
                seconds = time.perf_counter() - start
                route = route_label(scope)
                REQUESTS.labels(scope["method"], route, status).inc()
                REQUEST_SECONDS.labels(scope["method"], route).observe(seconds)
                ms = round(seconds * 1000, 1)
                fields = {
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": status,
                    "duration_ms": ms,
                }
                logger.info(
                    "%s %s %d %.1fms", *fields.values(), extra={"extra_fields": fields}
                )
