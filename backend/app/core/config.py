import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    app_env: str = "development"
    log_level: str = "INFO"
    # "json" writes one JSON object per line, for servers; "text" for local use.
    log_format: Literal["text", "json"] = "text"
    database_url: str = "postgresql+psycopg://localhost/decision_intelligence"
    github_token: str | None = None
    github_api_base_url: str = "https://api.github.com"
    ollama_base_url: str = "http://localhost:11434"
    gemma_model: str = "gemma3:4b"
    # Gemma on a 2-core CPU can take two minutes on one thread, longer when busy.
    ollama_timeout: float = 300.0
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    # Production only: folder of the built frontend, served from "/".
    frontend_dist: Path | None = None
    # Load both models when the server starts, so the first answer is not slow.
    warm_up_models: bool = False
    # When set, import, sync and extraction need this key in X-Admin-Key.
    admin_api_key: SecretStr | None = None
    # Run queued syncs and extractions in this process.
    run_job_worker: bool = True
    # Where a separate worker process (python -m app.run_worker) serves metrics.
    worker_metrics_port: int = 8001
    # Per client IP, for search and ask. 0 turns the limit off.
    questions_per_minute: int = 10
    # The same for each signed-in user.
    signed_in_questions_per_minute: int = 30
    # Fernet key that encrypts users' GitHub tokens. Sign-in is off without it.
    token_encryption_key: SecretStr | None = None
    # The SilS GitHub App, used to sign people in.
    github_app_client_id: str | None = None
    github_app_client_secret: SecretStr | None = None
    # The App's ID and the .pem private key it signs its requests with.
    # Kept outside the repository; acting as the App is off without them.
    github_app_id: str | None = None
    github_app_private_key_path: Path | None = None
    # Shared with GitHub to sign webhook deliveries. Webhooks are off without it.
    github_webhook_secret: SecretStr | None = None
    # Where this API is reachable from browsers; GitHub returns users here.
    public_url: str = "http://localhost:8000"
    # Where people land after signing in. The same as public_url in production.
    app_url: str = "http://localhost:5173"

    model_config = SettingsConfigDict(
        # SILS_ENV_FILE points elsewhere, as the browser tests do to ignore
        # a developer's own .env.
        env_file=os.environ.get("SILS_ENV_FILE", REPOSITORY_ROOT / ".env"),
        env_ignore_empty=True,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
