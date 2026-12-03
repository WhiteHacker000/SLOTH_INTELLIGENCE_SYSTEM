from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.db import crud
from app.github_app.auth import AppAuthFailed
from app.github_app.context import AppContext
from app.github_app.installs import on_installation, on_installation_repositories
from app.ingestion.github_client import RateLimit, RepositoryNotFound
from app.models import SyncStatus


class FakeGitHub:
    authenticated = True
    rate_limit = RateLimit(remaining=4999)

    def __enter__(self) -> "FakeGitHub":
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        if path.endswith("/issues"):
            return [{"number": 9000}]  # over the 5,000 limit for user imports
        name = path.removeprefix("/repos/")
        if name == "octo/gone":
            raise RepositoryNotFound("not found")
        return {
            "id": sum(map(ord, name)),
            "full_name": name,
            "html_url": f"https://x/{name}",
        }


class FakeAppAuth:
    def __init__(self, fail: bool = False) -> None:
        self.fail, self.forgotten = fail, []

    def installation_token(self, installation_id: int) -> str:
        if self.fail:
            raise AppAuthFailed("refused")
        return f"ghs_{installation_id}"

    def forget(self, installation_id: int) -> None:
        self.forgotten.append(installation_id)


@pytest.fixture
def ctx(db_session: Session) -> AppContext:
    db_session.commit = db_session.flush  # keep the test's rollback working
    syncs: list = []
    context = AppContext(FakeAppAuth(), lambda token: FakeGitHub(), syncs.append)  # type: ignore[arg-type]
    context.queue_sync = lambda repo_id, token: syncs.append((repo_id, token))
    context.syncs = syncs  # type: ignore[attr-defined]
    return context


def install(*repos: tuple[str, bool], action: str = "created") -> dict[str, Any]:
    listed = [{"full_name": name, "private": private} for name, private in repos]
    return {"action": action, "installation": {"id": 7}, "repositories": listed}


def repo(session: Session, name: str):  # noqa: ANN201
    found = crud.get_repository_by_full_name(session, name)
    if found:
        session.refresh(found)
    return found


def test_installing_imports_and_syncs_public_repos(
    db_session: Session, ctx: AppContext
) -> None:
    payload = install(("octo/big", False), ("octo/secret", True), ("octo/gone", False))

    assert on_installation(db_session, payload, ctx) == "imported 1"

    big = repo(db_session, "octo/big")
    assert (big.installation_id, big.sync_status) == (7, SyncStatus.RUNNING)
    assert ctx.syncs == [(big.id, "ghs_7")]  # type: ignore[attr-defined]
    assert repo(db_session, "octo/secret") is None


def test_uninstalling_keeps_the_data(db_session: Session, ctx: AppContext) -> None:
    on_installation(db_session, install(("octo/big", False)), ctx)

    assert on_installation(db_session, install(action="deleted"), ctx) == "uninstalled"
    assert repo(db_session, "octo/big").installation_id is None
    assert ctx.app_auth.forgotten == [7]  # type: ignore[union-attr]


def test_repos_can_be_added_and_removed_later(
    db_session: Session, ctx: AppContext
) -> None:
    on_installation(db_session, install(("octo/a", False)), ctx)
    payload = {
        "installation": {"id": 7},
        "repositories_added": [{"full_name": "octo/b", "private": False}],
        "repositories_removed": [{"full_name": "octo/a"}],
    }

    assert on_installation_repositories(db_session, payload, ctx) == "imported 1"
    assert repo(db_session, "octo/a").installation_id is None
    assert repo(db_session, "octo/b").installation_id == 7


def test_nothing_happens_without_a_token(db_session: Session, ctx: AppContext) -> None:
    ctx.app_auth = FakeAppAuth(fail=True)  # type: ignore[assignment]

    status = on_installation(db_session, install(("octo/big", False)), ctx)

    assert status == "no installation token"
    assert repo(db_session, "octo/big") is None
