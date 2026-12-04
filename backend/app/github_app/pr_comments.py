import logging
import re
from itertools import islice
from typing import Any

import httpx
from sqlalchemy.orm import Session

from app.db import crud
from app.github_app.activity import on_activity
from app.github_app.context import AppContext
from app.github_app.repo_config import load_config
from app.schemas.decisions import RelatedDecision, ReviewState
from app.services.pr_context import pull_request_context

# The same marker as the old GitHub Action, so its comment is reused.
MARKER = "<!-- decision-context -->"
MAX_FILES = 300
logger = logging.getLogger(__name__)
COMMENT_ACTIONS = {"opened", "reopened", "synchronize", "edited", "ready_for_review"}


def on_pull_request(session: Session, payload: dict[str, Any], ctx: AppContext) -> str:
    """Syncs the repository, then comments with past decisions the PR touches."""
    synced = on_activity(session, payload, ctx)
    if synced in ("not installed", "app not configured"):
        return synced
    if payload.get("action") not in COMMENT_ACTIONS:
        return synced
    try:
        commented = _comment(session, payload, ctx)
    except httpx.HTTPError:
        # A comment that fails to post never blocks the pull request.
        logger.exception("Could not comment on %s", payload["repository"]["full_name"])
        commented = "comment failed"
    return f"{synced}; {commented}"


def _comment(session: Session, payload: dict[str, Any], ctx: AppContext) -> str:
    repository = crud.get_repository_by_full_name(
        session, payload["repository"]["full_name"]
    )
    if not (repository and repository.installation_id and ctx.app_auth):
        return "not installed"
    if ctx.write is None or ctx.embedder is None:
        return "comments off"
    pr, repo_path = payload["pull_request"], f"/repos/{repository.full_name}"
    issue_path = f"{repo_path}/issues/{pr['number']}"
    token = ctx.app_auth.installation_token(repository.installation_id)
    with ctx.github_factory(token) as github:
        config = load_config(github, repository.full_name)
        if not config.comments:
            return "comments off in sils.yml"
        changed = github.paginate(f"{repo_path}/pulls/{pr['number']}/files")
        names = (f["filename"] for f in changed)
        files = list(islice(filter(config.keeps, names), MAX_FILES))
        comments = github.paginate(f"{issue_path}/comments")
        existing = next(
            (c["id"] for c in comments if MARKER in (c.get("body") or "")), None
        )
    title, description = (pr.get("title") or "")[:300], pr.get("body") or ""
    context = pull_request_context(
        session,
        ctx.embedder,
        repository,
        files,
        title,
        description,
        only_confirmed=config.only_confirmed,
    )
    body = render(context.decisions)
    if existing:
        body = body or f"{MARKER}\nNo past decisions found for these changes."
        ctx.write(
            token, "PATCH", f"{repo_path}/issues/comments/{existing}", {"body": body}
        )
        return "comment updated"
    if not body:
        return "no related decisions"
    ctx.write(token, "POST", f"{issue_path}/comments", {"body": body})
    return "commented"


def clean(text: str, limit: int = 300) -> str:
    """Make discussion text safe to post: no HTML, no @mentions, one line."""
    text = re.sub(r"<[^>]*>", "", text)
    text = re.sub(r"@(?=\w)", "@​", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def sentences(reasons: list[str]) -> str:
    """Join reasons as sentences, without doubling their own full stops."""
    return " ".join(r if r.endswith((".", "!", "?")) else f"{r}." for r in reasons)


def render(related: list[RelatedDecision]) -> str | None:
    if not related:
        return None
    lines = [MARKER, "### Past decisions related to this PR", ""]
    for item in related:
        d = item.decision
        files = ", ".join(f"`{clean(f, 120)}`" for f in item.matched_files[:3])
        lines.append(f"**{clean(d.title, 120)}**" + (f" · {files}" if files else ""))
        lines.append(f"> {clean(d.decision)}")
        lines.append(
            "- ✓ Confirmed by maintainers"
            if d.review is ReviewState.CONFIRMED
            else "- Not reviewed yet"
        )
        if d.rationale:
            lines.append(f"- Why: {clean(sentences(d.rationale[:2]))}")
        for alt in d.alternatives[:2]:
            lines.append(
                f"- Rejected: {clean(f'{alt.approach}: {alt.rejection_reason}')}"
            )
        links = dict.fromkeys(e.source_url for e in d.evidence)
        sources = " · ".join(f"[source {i}]({u})" for i, u in enumerate(links, 1))
        lines += [f"- {sources}", ""]
    lines.append(
        "<sub>Found in past issues and PRs by SilS. "
        "Check the sources before relying on it.</sub>"
    )
    return "\n".join(lines)


def github_write(token: str, method: str, path: str, body: dict) -> None:
    response = httpx.request(
        method,
        f"https://api.github.com{path}",
        json=body,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
        },
        timeout=15,
    )
    response.raise_for_status()
