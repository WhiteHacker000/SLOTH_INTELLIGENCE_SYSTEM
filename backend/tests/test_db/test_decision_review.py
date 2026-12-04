"""Maintainers confirming, rejecting and correcting extracted decisions."""

from typing import Any

from sqlalchemy.orm import Session

from app.models import Decision, Repository
from app.schemas.decisions import ReviewState
from tests.test_db import test_repository_permissions as permissions
from tests.test_db.test_extraction import FakeModel, decision, make_pr, run
from tests.test_db.test_repository_permissions import repo

# A signed-in user who is not the admin; set ["push"] to make them a maintainer.
signed_in = permissions.api


def saved(session: Session, repository: Repository) -> Decision:
    item = Decision(
        repository_id=repository.id,
        title="Drop Python 3.8",
        context="",
        decision="Stop supporting Python 3.8.",
        status="accepted",
        extraction_model="gemma3:4b",
        embedding=[0.1] * 384,
    )
    session.add(item)
    session.flush()
    return item


def patch(signed_in: dict, item: Decision, body: dict) -> Any:
    url = f"/api/v1/repositories/{item.repository_id}/decisions/{item.id}"
    return signed_in["client"].patch(url, json=body)


def test_new_decisions_are_unreviewed(signed_in: dict, db_session: Session) -> None:
    item = saved(db_session, repo(db_session))

    [read] = (
        signed_in["client"]
        .get(f"/api/v1/repositories/{item.repository_id}/decisions")
        .json()
    )

    assert read["review"] == "unreviewed"
    assert read["reviewed_by"] is None


def test_only_people_who_can_push_may_review(
    signed_in: dict, db_session: Session
) -> None:
    item = saved(db_session, repo(db_session))

    response = patch(signed_in, item, {"review": "confirmed"})

    assert response.status_code == 403
    assert item.review is ReviewState.UNREVIEWED


def test_maintainer_confirms_and_rejects(signed_in: dict, db_session: Session) -> None:
    signed_in["push"] = True
    item = saved(db_session, repo(db_session))

    confirmed = patch(signed_in, item, {"review": "confirmed"}).json()
    assert (confirmed["review"], confirmed["reviewed_by"]) == ("confirmed", "octo")

    assert patch(signed_in, item, {"review": "rejected"}).json()["review"] == "rejected"
    assert item.reviewed_at is not None


def test_correcting_the_text_confirms_and_clears_the_vector(
    signed_in: dict, db_session: Session
) -> None:
    signed_in["push"] = True
    item = saved(db_session, repo(db_session))

    read = patch(signed_in, item, {"decision": "Support Python 3.9 and later."}).json()

    assert read["decision"] == "Support Python 3.9 and later."
    assert read["review"] == "confirmed"
    assert item.embedding is None


def test_unknown_decision_is_not_found(signed_in: dict, db_session: Session) -> None:
    signed_in["push"] = True
    item = saved(db_session, repo(db_session))
    other = Repository(full_name="c/d", html_url="https://github.com/c/d")
    db_session.add(other)
    db_session.flush()

    url = f"/api/v1/repositories/{other.id}/decisions/{item.id}"
    assert (
        signed_in["client"].patch(url, json={"review": "confirmed"}).status_code == 404
    )


def test_extracting_again_keeps_reviewed_decisions(db_session: Session) -> None:
    pr = make_pr(db_session)
    model = FakeModel([decision(("M1", "we will drop it"))])
    [first] = run(db_session, pr, model)
    first.review = ReviewState.CONFIRMED

    [second] = run(db_session, pr, model)

    assert db_session.get(Decision, first.id) is not None
    assert second.id != first.id
