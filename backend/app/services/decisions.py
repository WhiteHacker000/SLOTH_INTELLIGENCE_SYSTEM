import logging
import time
from collections import defaultdict
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.metrics import THREAD_SECONDS
from app.db.session import SessionLocal
from app.extraction.extractor import extract_decisions
from app.generation.llm import (
    InvalidModelOutput,
    LanguageModelError,
    get_language_model,
)
from app.models import Comment, Decision, DecisionEvidence, Discussion, Repository
from app.schemas.decisions import (
    DecisionRead,
    DecisionReview,
    EvidenceRead,
    ReviewState,
)
from app.services.code_links import code_for

logger = logging.getLogger(__name__)

# About 15 seconds per thread on a laptop, so one run takes a few minutes.
THREADS_PER_RUN = 15


def list_decisions(
    session: Session, repository: Repository, ids: list[UUID] | None = None
) -> list[DecisionRead]:
    query = select(Decision).where(Decision.repository_id == repository.id)
    if ids is not None:
        query = query.where(Decision.id.in_(ids))
    decisions = list(session.scalars(query.order_by(Decision.created_at.desc())))
    code = code_for(session, repository, [d.id for d in decisions])
    evidence: dict[UUID, list[EvidenceRead]] = defaultdict(list)
    for item in session.scalars(
        select(DecisionEvidence).where(
            DecisionEvidence.decision_id.in_([d.id for d in decisions])
        )
    ):
        evidence[item.decision_id].append(
            EvidenceRead(excerpt=item.excerpt, source_url=item.source_url)
        )
    return [
        DecisionRead(
            id=d.id,
            title=d.title,
            decision=d.decision,
            rationale=d.rationale,
            alternatives=d.alternatives,
            evidence=evidence[d.id],
            code=code.get(d.id, []),
            review=d.review,
            reviewed_by=d.reviewed_by,
        )
        for d in decisions
    ]


def review_decision(
    session: Session, decision: Decision, change: DecisionReview, reviewer: str
) -> None:
    """Record a maintainer's verdict. Correcting the text also confirms it."""
    edits = change.model_dump(
        include={"title", "decision", "rationale"}, exclude_none=True
    )
    for field, value in edits.items():
        setattr(decision, field, value)
    if "title" in edits or "decision" in edits:
        # The vector no longer matches the text; it is rebuilt when next needed.
        decision.embedding = None
    decision.review = change.review or (
        ReviewState.CONFIRMED if edits else decision.review
    )
    decision.reviewed_by = reviewer
    decision.reviewed_at = datetime.now(UTC)
    session.commit()


def threads_to_extract(
    session: Session, repository_id: UUID, limit: int = THREADS_PER_RUN
) -> list[UUID]:
    """The most-discussed threads that have not been processed yet."""
    comment_count = (
        select(func.count())
        .where(Comment.discussion_id == Discussion.id)
        .scalar_subquery()
    )
    return list(
        session.scalars(
            select(Discussion.id)
            .where(
                Discussion.repository_id == repository_id,
                Discussion.decisions_extracted_at.is_(None),
            )
            .order_by(comment_count.desc(), Discussion.number)
            .limit(limit)
        )
    )


def run_extraction(discussion_ids: list[UUID]) -> None:
    """Extract decisions thread by thread, saving each one.

    Threads already done are skipped, so a retried job picks up where it
    stopped. A thread the model cannot handle is skipped; if the model is
    down or too slow, the error is raised so the job queue can retry later.
    """
    model, model_name = get_language_model(), get_settings().gemma_model
    with SessionLocal() as session:
        for discussion_id in discussion_ids:
            discussion = session.get(Discussion, discussion_id)
            if discussion is None or discussion.decisions_extracted_at is not None:
                continue
            start, outcome = time.perf_counter(), "extracted"
            try:
                extract_decisions(session, model, model_name, discussion)
            except InvalidModelOutput as error:
                logger.warning("Skipped thread #%d: %s", discussion.number, error)
                session.rollback()
                outcome = "skipped"
            except LanguageModelError:
                session.rollback()
                outcome = "model_error"
                raise
            finally:
                THREAD_SECONDS.labels(outcome).observe(time.perf_counter() - start)
            discussion.decisions_extracted_at = datetime.now(UTC)
            session.commit()
