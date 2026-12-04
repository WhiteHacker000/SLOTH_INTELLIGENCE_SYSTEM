import base64
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db import crud
from app.github_app import pr_comments
from app.github_app.context import AppContext
from app.github_app.pr_comments import MARKER, on_pull_request, render
from app.ingestion.github_client import RepositoryNotFound
from app.schemas.decisions import (
    DecisionRead,
    PullRequestContext,
    RelatedDecision,
    ReviewState,
)

DECISION = RelatedDecision(
    decision=DecisionRead(
        id=uuid4(),
        title="Use <b>Postgres</b>",
        decision="Store data in Postgres, says @octo.",
        rationale=["One database to run."],
        alternatives=[],
        evidence=[{"excerpt": "x", "source_url": "https://github.com/o/r/issues/1"}],
    ),
    matched_files=["db.py"],
    score=1.0,
)


class FakeGitHub:
    def __init__(self, comments: list[dict], config: str | None = None) -> None:
        self.comments, self.config = comments, config

    def get_json(self, path: str, params: Any = None) -> Any:
        if self.config is None:
            raise RepositoryNotFound("no sils.yml")
        return {"content": base64.b64encode(self.config.encode()).decode()}

    def __enter__(self) -> "FakeGitHub":
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def paginate(self, path: str, params: Any = None) -> Any:
        if path.endswith("/files"):
            return iter([{"filename": "db.py"}, {"filename": "docs/db.md"}])
        return iter(self.comments)


class FakeAppAuth:
    def installation_token(self, installation_id: int) -> str:
        return "ghs_1"


@pytest.fixture
def setup(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    crud.create_repository(
        db_session, full_name="o/r", github_id=1, html_url="u", installation_id=7
    )
    state: dict[str, Any] = {"comments": [], "writes": [], "found": [DECISION]}

    def context(session, embedder, repository, files, *rest, **options):  # noqa: ANN001, ANN003, ANN202
        state["files"], state["options"] = files, options
        return PullRequestContext(repository_full_name="o/r", decisions=state["found"])

    monkeypatch.setattr(pr_comments, "pull_request_context", context)
    state["ctx"] = AppContext(
        FakeAppAuth(),  # type: ignore[arg-type]
        lambda token: FakeGitHub(state["comments"], state.get("config")),
        lambda repo_id, token: None,
        object(),  # type: ignore[arg-type]
        lambda *write: state["writes"].append(write),
    )
    return state


def opened(action: str = "opened") -> dict[str, Any]:
    return {
        "action": action,
        "repository": {"full_name": "o/r"},
        "pull_request": {"number": 5, "title": "Move to Postgres", "body": ""},
    }


def test_a_new_pr_gets_one_comment(db_session: Session, setup: dict) -> None:
    status = on_pull_request(db_session, opened(), setup["ctx"])

    assert status == "sync queued; commented"
    token, method, path, body = setup["writes"][0]
    assert (token, method, path) == ("ghs_1", "POST", "/repos/o/r/issues/5/comments")
    assert "Use Postgres" in body["body"] and MARKER in body["body"]


def test_a_push_edits_the_same_comment(db_session: Session, setup: dict) -> None:
    setup["comments"].append({"id": 99, "body": f"{MARKER}\nold"})
    setup["found"] = []

    status = on_pull_request(db_session, opened("synchronize"), setup["ctx"])

    assert status.endswith("comment updated")
    _, method, path, body = setup["writes"][0]
    assert (method, path) == ("PATCH", "/repos/o/r/issues/comments/99")
    assert "No past decisions" in body["body"]


def test_quiet_when_nothing_matches(db_session: Session, setup: dict) -> None:
    setup["found"] = []

    assert on_pull_request(db_session, opened(), setup["ctx"]).endswith(
        "no related decisions"
    )
    assert setup["writes"] == []


def test_closing_a_pr_only_syncs(db_session: Session, setup: dict) -> None:
    on_pull_request(db_session, opened("closed"), setup["ctx"])

    assert setup["writes"] == []


def test_the_comment_strips_html_and_mentions() -> None:
    body = render([DECISION])

    assert "<b>" not in body and "@​octo" in body
    assert "[source 1](https://github.com/o/r/issues/1)" in body


def test_sils_yml_can_turn_comments_off(db_session: Session, setup: dict) -> None:
    setup["config"] = "comments: false\n"

    status = on_pull_request(db_session, opened(), setup["ctx"])

    assert status.endswith("comments off in sils.yml")
    assert setup["writes"] == []


def test_sils_yml_ignored_paths_are_not_matched(
    db_session: Session, setup: dict
) -> None:
    setup["config"] = "ignore_paths: ['docs/*']\n"

    on_pull_request(db_session, opened(), setup["ctx"])

    assert setup["files"] == ["db.py"]


def test_a_broken_sils_yml_is_ignored(db_session: Session, setup: dict) -> None:
    setup["config"] = "comments: [not a bool\n"

    assert on_pull_request(db_session, opened(), setup["ctx"]).endswith("commented")


def test_sils_yml_can_cite_only_confirmed(db_session: Session, setup: dict) -> None:
    setup["config"] = "only_confirmed: true\n"

    on_pull_request(db_session, opened(), setup["ctx"])

    assert setup["options"] == {"only_confirmed": True}


def test_the_comment_says_whether_maintainers_confirmed() -> None:
    confirmed = DECISION.model_copy(deep=True)
    confirmed.decision.review = ReviewState.CONFIRMED

    assert "Not reviewed yet" in render([DECISION])
    assert "Confirmed by maintainers" in render([confirmed])


def test_reasons_read_as_sentences_without_doubled_stops() -> None:
    reasons = ["PyPy cannot build it.", "Only 3x slower", "Is it?"]

    assert pr_comments.sentences(reasons) == (
        "PyPy cannot build it. Only 3x slower. Is it?"
    )
