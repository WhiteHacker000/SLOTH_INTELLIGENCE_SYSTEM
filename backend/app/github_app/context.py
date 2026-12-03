from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from uuid import UUID

from app.github_app.auth import AppAuth
from app.ingestion.github_client import GitHubReader


@dataclass
class AppContext:
    """What webhook handlers need besides the database."""

    app_auth: AppAuth | None
    github_factory: Callable[[str | None], AbstractContextManager[GitHubReader]]
    queue_sync: Callable[[UUID, str], None]
