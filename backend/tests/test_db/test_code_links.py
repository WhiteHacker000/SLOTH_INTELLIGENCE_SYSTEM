from datetime import UTC, datetime

from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy.orm import Session

from app.db import crud
from app.db.session import get_session
from app.embeddings.embedder import EmbeddingsUnavailable, get_embedder
from app.main import app
from app.models import CommentKind, Decision, DecisionEvidence, DiscussionKind
from app.schemas.decisions import DecisionStatus, ReviewState
from app.services.code_links import code_for, related_decisions

CREATED = datetime(2026, 1, 2, tzinfo=UTC)
WEB = "https://github.com/a/b"


def seed(session: Session):
    """One PR with a decision about the cache, one issue about the docs."""
    repo = crud.create_repository(
        session, full_name="a/b", html_url=WEB, default_branch="main"
    )
    pr = crud.upsert_discussion(
        session,
        repo.id,
        kind=DiscussionKind.PULL_REQUEST,
        github_id=7,
        number=7,
        title="Drop the cache lock",
        state="closed",
        source_url=f"{WEB}/pull/7",
        created_at=CREATED,
    )
    crud.replace_discussion_files(
        session,
        pr.id,
        [
            {"path": "src/cache.py", "status": "modified"},
            {"path": "src/lock.py", "status": "removed"},
        ],
    )
    review = crud.upsert_comment(
        session,
        pr.id,
        kind=CommentKind.REVIEW_COMMENT,
        github_id=70,
        body="The lock is not needed with the GIL",
        source_url=f"{WEB}/pull/7#discussion_r70",
        created_at=CREATED,
        path="src/cache.py",
        line=42,
        commit_sha="abc123",
    )
    cache = add_decision(session, repo.id, pr.id, review.id, "Remove the cache lock")
    issue = crud.upsert_discussion(
        session,
        repo.id,
        kind=DiscussionKind.ISSUE,
        github_id=8,
        number=8,
        title="Docs",
        state="open",
        source_url=f"{WEB}/issues/8",
        created_at=CREATED,
    )
    other = add_decision(session, repo.id, issue.id, None, "Keep docs short")
    return repo, cache, other


def add_decision(session, repo_id, discussion_id, comment_id, title) -> Decision:
    decision = Decision(
        repository_id=repo_id,
        title=title,
        context="",
        decision=title,
        rationale=[],
        alternatives=[],
        trade_offs=[],
        status=DecisionStatus.ACCEPTED,
        extraction_model="test",
    )
    session.add(decision)
    session.flush()
    session.add(
        DecisionEvidence(
            decision_id=decision.id,
            discussion_id=discussion_id,
            comment_id=comment_id,
            excerpt="quote",
            source_url=f"{WEB}/pull/7",
        )
    )
    session.flush()
    return decision


def test_decisions_link_to_changed_files_and_reviewed_lines(db_session: Session):
    repo, cache, other = seed(db_session)

    code = code_for(db_session, repo, [cache.id, other.id])

    assert [(c.path, c.line, c.url) for c in code[cache.id]] == [
        ("src/cache.py", 42, f"{WEB}/blob/abc123/src/cache.py#L42"),
        ("src/lock.py", None, f"{WEB}/blob/main/src/lock.py"),
    ]
    assert other.id not in code


def ranked(session, repo_id, files, vector=None):
    return [
        (m.decision_id, m.files, m.similarity, round(score, 2))
        for m, score in related_decisions(session, repo_id, files, 5, vector)
    ]


def unit(i: int) -> list[float]:
    return [1.0 if j == i else 0.0 for j in range(384)]


def test_same_file_ranks_above_same_folder(db_session: Session):
    repo, cache, _ = seed(db_session)

    exact = ranked(db_session, repo.id, ["src/cache.py"])
    nearby = ranked(db_session, repo.id, ["src/new.py"])

    assert exact == [(cache.id, ["src/cache.py", "src/lock.py"], None, 1.3)]
    assert nearby == [(cache.id, ["src/cache.py", "src/lock.py"], None, 0.6)]
    assert ranked(db_session, repo.id, ["README.md"]) == []


def test_decisions_also_match_by_meaning(db_session: Session):
    repo, cache, docs = seed(db_session)
    docs.embedding, cache.embedding = unit(0), unit(1)
    db_session.flush()

    both = ranked(db_session, repo.id, ["src/cache.py"], vector=unit(0))

    assert both == [
        (cache.id, ["src/cache.py", "src/lock.py"], None, 1.3),
        (docs.id, [], 1.0, 1.0),
    ]


class FakeEmbedder:
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [unit(0) if "docs" in t.lower() else unit(1) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return unit(0)


class MissingEmbedder(FakeEmbedder):
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        raise EmbeddingsUnavailable("not installed")


def post(session: Session, embedder, **body) -> Response:
    app.dependency_overrides[get_session] = lambda: session
    app.dependency_overrides[get_embedder] = lambda: embedder
    try:
        return TestClient(app).post("/api/v1/pr-context", json=body)
    finally:
        app.dependency_overrides.clear()


def test_pr_context_endpoint(db_session: Session):
    seed(db_session)

    found = post(
        db_session, FakeEmbedder(), repository_full_name="a/b", files=["src/cache.py"]
    )
    missing = post(
        db_session, FakeEmbedder(), repository_full_name="x/y", files=["a.py"]
    )

    assert missing.status_code == 404
    [related] = found.json()["decisions"]
    assert related["decision"]["title"] == "Remove the cache lock"
    assert related["matched_files"] == ["src/cache.py", "src/lock.py"]
    assert related["similarity"] is None
    assert related["decision"]["code"][0]["line"] == 42


def test_pr_title_finds_decisions_about_other_files(db_session: Session):
    _, cache, docs = seed(db_session)

    response = post(
        db_session,
        FakeEmbedder(),
        repository_full_name="a/b",
        files=["README.md"],
        title="Shorten the docs",
    )

    [related] = response.json()["decisions"]
    assert related["decision"]["title"] == "Keep docs short"
    assert related["similarity"] == 1.0
    assert docs.embedding is not None and cache.embedding is not None


def test_without_embeddings_matching_falls_back_to_files(db_session: Session):
    seed(db_session)

    response = post(
        db_session,
        MissingEmbedder(),
        repository_full_name="a/b",
        files=["src/cache.py"],
        title="Shorten the docs",
    )

    assert [r["decision"]["title"] for r in response.json()["decisions"]] == [
        "Remove the cache lock"
    ]


def test_rejected_decisions_are_never_matched(db_session: Session):
    repo, cache, _ = seed(db_session)
    cache.review = ReviewState.REJECTED
    db_session.flush()

    assert ranked(db_session, repo.id, ["src/cache.py"]) == []


def test_only_confirmed_skips_unreviewed_decisions(db_session: Session):
    repo, cache, _ = seed(db_session)

    def confirmed_only():  # noqa: ANN202
        return related_decisions(db_session, repo.id, ["src/cache.py"], 5, None, True)

    assert confirmed_only() == []
    cache.review = ReviewState.CONFIRMED
    db_session.flush()
    assert [m.decision_id for m, _ in confirmed_only()] == [cache.id]
