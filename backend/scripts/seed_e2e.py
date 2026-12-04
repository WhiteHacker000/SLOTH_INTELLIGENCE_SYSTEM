"""Seed one demo repository for the browser tests, replacing any earlier copy.

Run from backend/: python -m scripts.seed_e2e (uses DATABASE_URL).
"""

from datetime import UTC, datetime

from sqlalchemy import delete

from app.db import crud
from app.db.session import SessionLocal
from app.models import Decision, DecisionEvidence, DiscussionKind, Repository
from app.schemas.decisions import DecisionStatus, ReviewState

NAME, WEB = "e2e/demo", "https://github.com/e2e/demo"
DECISIONS = [
    ("Use PostgreSQL", "Store everything in PostgreSQL.", ReviewState.CONFIRMED),
    ("Drop Python 3.8", "Stop supporting Python 3.8.", ReviewState.UNREVIEWED),
    ("Rewrite in Rust", "Rewrite the backend in Rust.", ReviewState.REJECTED),
]


def seed() -> None:
    with SessionLocal() as session:
        session.execute(delete(Repository).where(Repository.full_name == NAME))
        repo = crud.create_repository(session, full_name=NAME, html_url=WEB)
        when = datetime(2026, 1, 2, tzinfo=UTC)
        for number, (title, text, review) in enumerate(DECISIONS, start=1):
            url = f"{WEB}/issues/{number}"
            thread = crud.upsert_discussion(
                session,
                repo.id,
                kind=DiscussionKind.ISSUE,
                github_id=number,
                number=number,
                title=title,
                state="closed",
                source_url=url,
                created_at=when,
            )
            decision = Decision(
                repository_id=repo.id,
                title=title,
                context="",
                decision=text,
                rationale=[f"Agreed in issue #{number}."],
                status=DecisionStatus.ACCEPTED,
                extraction_model="e2e",
                review=review,
                reviewed_by=None if review is ReviewState.UNREVIEWED else "admin",
            )
            session.add(decision)
            session.flush()
            session.add(
                DecisionEvidence(
                    decision_id=decision.id,
                    discussion_id=thread.id,
                    excerpt=f"We decided: {text}",
                    source_url=url,
                )
            )
        session.commit()


if __name__ == "__main__":
    seed()
