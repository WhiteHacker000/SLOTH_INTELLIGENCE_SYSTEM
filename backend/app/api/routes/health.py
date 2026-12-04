from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.db.session import get_session
from app.schemas.health import HealthResponse, ReadinessChecks, ReadinessResponse
from app.services import health
from app.services.health import Checks, get_checks

router = APIRouter(tags=["health"])
HEALTHY = {"ok", "running", "off"}


@router.get("/health", response_model=HealthResponse)
def health_check() -> HealthResponse:
    """The process is up. For load balancers and restarts."""
    return HealthResponse(status="ok")


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    responses={503: {"model": ReadinessResponse}},
)
def readiness(
    response: Response,
    session: Annotated[Session, Depends(get_session)],
    checks: Annotated[Checks, Depends(get_checks)],
) -> ReadinessResponse:
    """What works right now: the database, Ollama, embeddings and the worker."""
    database = health.database_ok(session)
    result = ReadinessChecks(
        database="ok" if database else "unreachable",
        ollama=checks.ollama(),
        embeddings=checks.embeddings(),
        worker=checks.worker(),
    )
    if not database:
        response.status_code = 503
        status = "unavailable"
    elif HEALTHY.issuperset(result.model_dump().values()):
        status = "ready"
    else:
        status = "degraded"
    return ReadinessResponse(
        status=status,
        checks=result,
        queue=health.queue_depth(session) if database else {},
    )
