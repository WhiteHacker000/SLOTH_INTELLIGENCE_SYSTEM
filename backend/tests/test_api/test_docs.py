import pytest
from fastapi.testclient import TestClient

from app import main
from app.core.config import Settings


@pytest.mark.parametrize(("env", "status"), [("development", 200), ("production", 404)])
def test_api_docs_are_hidden_in_production(
    monkeypatch: pytest.MonkeyPatch, env: str, status: int
) -> None:
    settings = Settings(_env_file=None, app_env=env)
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    client = TestClient(main.create_app())

    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == status, path
