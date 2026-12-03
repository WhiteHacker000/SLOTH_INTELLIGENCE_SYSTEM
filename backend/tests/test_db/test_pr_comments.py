from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.db import crud
from app.github_app import pr_comments
from app.github_app.context import AppContext
from app.github_app.pr_comments import MARKER, on_pull_request, render
from app.schemas.decisions import DecisionRead, PullRequestContext, RelatedDecision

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
    def __init__(self, comments: list[dict]) -> None:
        self.comments = comments

    def __enter__(self) -> "FakeGitHub":
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def paginate(self, path: str, params: Any = None) -> Any:
        if path.endswith("/files"):
            return iter([{"filename": "db.py"}])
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
    monkeypatch.setattr(
        pr_comments,
        "pull_request_context",
        lambda *args: PullRequestContext(
            repository_full_name="o/r", decisions=state["found"]
        ),
    )
    state["ctx"] = AppContext(
        FakeAppAuth(),  # type: ignore[arg-type]
        lambda token: FakeGitHub(state["comments"]),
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
