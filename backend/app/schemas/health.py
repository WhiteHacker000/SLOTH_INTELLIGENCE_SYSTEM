from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: Literal["ok"]


class ReadinessChecks(BaseModel):
    database: Literal["ok", "unreachable"]
    ollama: Literal["ok", "model missing", "unreachable"]
    embeddings: Literal["ok", "not installed"]
    worker: Literal["running", "stopped", "off"]


class ReadinessResponse(BaseModel):
    """`unavailable` (503) without the database; `degraded` if anything else fails."""

    status: Literal["ready", "degraded", "unavailable"]
    checks: ReadinessChecks
    # Queued jobs by kind; empty when the database is unreachable.
    queue: dict[str, int]
