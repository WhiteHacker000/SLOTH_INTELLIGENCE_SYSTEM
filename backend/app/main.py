import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from app.api.router import api_router
from app.core.config import get_settings
from app.core.logging import RequestLogMiddleware, configure_logging
from app.core.metrics import metrics_endpoint, register_queue_collector
from app.services.worker import start_worker

logger = logging.getLogger(__name__)


def warm_up_models() -> None:
    """Load the embedding model and Gemma once, so the first real request is fast."""
    from app.embeddings.embedder import get_embedder
    from app.generation.llm import get_language_model

    try:
        get_embedder().embed_query("warm up")
        get_language_model().generate_json(
            "Reply with {}.", "warm up", {"type": "object"}
        )
        logger.info("Models are loaded")
    except Exception:
        logger.exception("Model warm-up failed; the first request will load them")


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    if settings.warm_up_models:
        # In a thread so the server starts answering straight away.
        threading.Thread(target=warm_up_models, daemon=True).start()
    stop = start_worker() if settings.run_job_worker else None
    yield
    if stop is not None:
        stop.set()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_format)

    # The interactive API docs are for development; a public server hides them.
    docs = settings.app_env != "production"
    application = FastAPI(
        title="Open-Source Decision Intelligence API",
        version="0.1.0",
        description="Foundation API for evidence-grounded project knowledge recovery.",
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )
    application.add_middleware(RequestLogMiddleware)
    application.include_router(api_router, prefix="/api/v1")
    # Blocked from outside by Caddy; only the server's Prometheus reads it.
    application.add_route("/metrics", metrics_endpoint, include_in_schema=False)
    if settings.frontend_dist:
        # Mounted last so /api routes always win.
        application.mount(
            "/", StaticFiles(directory=settings.frontend_dist, html=True), name="ui"
        )
    return application


app = create_app()
register_queue_collector()
