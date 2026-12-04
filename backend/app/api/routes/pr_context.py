from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db import crud
from app.db.session import get_session
from app.embeddings.embedder import Embedder, get_embedder
from app.schemas.decisions import PullRequestContext, PullRequestContextRequest
from app.services.pr_context import pull_request_context

router = APIRouter(tags=["pull requests"])


@router.post("/pr-context", response_model=PullRequestContext)
def pr_context(
    body: PullRequestContextRequest,
    session: Annotated[Session, Depends(get_session)],
    embedder: Annotated[Embedder, Depends(get_embedder)],
) -> PullRequestContext:
    """Past decisions about the files a pull request changes, or its topic."""
    repository = crud.get_repository_by_full_name(session, body.repository_full_name)
    if repository is None:
        raise HTTPException(404, "Repository not found")
    return pull_request_context(
        session, embedder, repository, body.files, body.title, body.body, body.limit
    )
