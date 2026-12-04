from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field


class DecisionStatus(StrEnum):
    PROPOSED = "proposed"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    UNRESOLVED = "unresolved"


class ReviewState(StrEnum):
    """Whether a maintainer has checked what the model extracted."""

    UNREVIEWED = "unreviewed"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class RejectedAlternative(BaseModel):
    approach: str
    rejection_reason: str


class EvidenceQuote(BaseModel):
    """A message id from the thread and a short quote copied from it."""

    message_id: str
    quote: str = Field(min_length=1, max_length=300)


class DecisionExtraction(BaseModel):
    """One decision as returned by the model, before it is checked."""

    title: str = Field(max_length=200)
    context: str
    decision: str
    rationale: list[str]
    alternatives: list[RejectedAlternative]
    trade_offs: list[str]
    status: DecisionStatus
    # Self-reported by the model, not a calibrated probability.
    confidence: float = Field(ge=0, le=1)
    evidence: list[EvidenceQuote] = Field(min_length=1)


class ExtractionResult(BaseModel):
    decisions: list[DecisionExtraction] = Field(max_length=5)


class EvidenceRead(BaseModel):
    excerpt: str
    source_url: str


class CodeReference(BaseModel):
    """A file a decision touched, with the line when a review pointed at one."""

    path: str
    line: int | None = None
    url: str


class DecisionRead(BaseModel):
    """What the decision explorer shows."""

    id: UUID
    title: str
    decision: str
    rationale: list[str]
    alternatives: list[RejectedAlternative]
    evidence: list[EvidenceRead]
    code: list[CodeReference] = []
    review: ReviewState = ReviewState.UNREVIEWED
    reviewed_by: str | None = None


class DecisionReview(BaseModel):
    """A maintainer's verdict, or corrected text (which also confirms it)."""

    review: ReviewState | None = None
    title: str | None = Field(default=None, min_length=1, max_length=200)
    decision: str | None = Field(default=None, min_length=1, max_length=2000)
    rationale: list[str] | None = Field(default=None, max_length=10)


class PullRequestContextRequest(BaseModel):
    repository_full_name: str
    files: list[str] = Field(default=[], max_length=300)
    # The PR's title and description, to also match decisions by meaning.
    title: str = Field(default="", max_length=300)
    body: str = Field(default="", max_length=65_536)
    limit: int = Field(default=5, ge=1, le=20)


class RelatedDecision(BaseModel):
    decision: DecisionRead
    matched_files: list[str]
    # Meaning match with the PR's title and description, when close enough.
    similarity: float | None = None
    score: float


class PullRequestContext(BaseModel):
    repository_full_name: str
    decisions: list[RelatedDecision]


class ExtractionStarted(BaseModel):
    repository_id: UUID
    threads: int
    message: str
