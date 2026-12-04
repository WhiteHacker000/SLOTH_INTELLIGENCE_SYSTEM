"""Prometheus metrics, served at /metrics for the server's own Prometheus.

Labels only take values from fixed sets (route templates, job kinds, known
webhook events), so a caller cannot create new time series.
"""

import logging
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    REGISTRY,
    Counter,
    Histogram,
    generate_latest,
)
from prometheus_client.core import GaugeMetricFamily
from prometheus_client.registry import Collector
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger(__name__)

REQUESTS = Counter(
    "sils_http_requests_total", "HTTP requests", ["method", "route", "status"]
)
REQUEST_SECONDS = Histogram(
    "sils_http_request_seconds", "Time to answer HTTP requests", ["method", "route"]
)
JOBS = Counter("sils_jobs_total", "Finished job runs", ["kind", "outcome"])
JOB_SECONDS = Histogram(
    "sils_job_seconds",
    "Time a job run took",
    ["kind"],
    buckets=(1, 5, 15, 30, 60, 120, 300, 600, 1800, 3600),
)
WEBHOOKS = Counter(
    "sils_webhook_deliveries_total", "GitHub App deliveries", ["event", "result"]
)
THREAD_SECONDS = Histogram(
    "sils_extraction_thread_seconds",
    "Time Gemma took to extract one thread",
    ["outcome"],
    buckets=(2, 5, 10, 15, 20, 30, 45, 60, 90, 120, 300),
)


def route_label(scope: dict) -> str:
    """The matched route's template, such as /api/v1/repositories/{repository_id}.

    Included routers only know their own part of the path, so the prefix is
    taken from the real path in front of that part.
    """
    route = scope.get("route")
    template = getattr(route, "path_format", "") if route else ""
    if not template:
        return "static" if route else "unmatched"
    params = {k: str(v) for k, v in scope.get("path_params", {}).items()}
    try:
        concrete = template.format(**params)
    except (KeyError, IndexError):
        return template
    path = scope["path"]
    return path[: -len(concrete)] + template if path.endswith(concrete) else template


class QueueCollector(Collector):
    """Queued jobs by kind, counted in the database when Prometheus scrapes."""

    def __init__(self, sessions: Callable[[], AbstractContextManager[Session]]):
        self.sessions = sessions

    def collect(self) -> Iterator[GaugeMetricFamily]:
        from app.models import Job, JobKind, JobStatus

        gauge = GaugeMetricFamily(
            "sils_jobs_queued", "Jobs waiting to run", labels=["kind"]
        )
        try:
            with self.sessions() as session:
                counts = dict(
                    session.execute(
                        select(Job.kind, func.count())
                        .where(Job.status == JobStatus.QUEUED)
                        .group_by(Job.kind)
                    ).all()
                )
        except Exception:
            logger.warning("Could not count queued jobs for metrics")
            return
        for kind in JobKind:
            gauge.add_metric([str(kind)], counts.get(kind, 0))
        yield gauge


def register_queue_collector() -> None:
    from app.db.session import SessionLocal

    REGISTRY.register(QueueCollector(SessionLocal))


def metrics_endpoint(_: Request) -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
