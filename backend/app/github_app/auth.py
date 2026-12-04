import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import jwt

from app.core.config import Settings

API_URL = "https://api.github.com"
# GitHub accepts App JWTs for at most 10 minutes; leave room for clock drift.
JWT_LIFETIME = timedelta(minutes=9)
CLOCK_DRIFT = timedelta(seconds=60)
# Get a new installation token this long before the old one expires.
RENEW_BEFORE = timedelta(minutes=5)


class AppAuthFailed(RuntimeError):
    pass


@dataclass
class InstallationToken:
    value: str
    expires_at: datetime


class AppAuth:
    """Acts as the SilS GitHub App: signs App JWTs and gets installation tokens.

    Installation tokens last an hour and are reused until close to expiry.
    """

    def __init__(
        self,
        app_id: str,
        private_key: str,
        api_base_url: str = API_URL,
        http: httpx.Client | None = None,
    ) -> None:
        self.app_id, self.private_key = app_id, private_key
        self.api_base_url = api_base_url
        self.http = http or httpx.Client(timeout=10)
        self._tokens: dict[int, InstallationToken] = {}
        self._lock = threading.Lock()

    def app_jwt(self, now: datetime | None = None) -> str:
        now = now or datetime.now(UTC)
        claims = {
            "iat": int((now - CLOCK_DRIFT).timestamp()),
            "exp": int((now + JWT_LIFETIME).timestamp()),
            "iss": self.app_id,
        }
        return jwt.encode(claims, self.private_key, algorithm="RS256")

    def app_request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """A request made as the App itself, such as listing its deliveries."""
        try:
            return self.http.request(
                method,
                f"{self.api_base_url}{path}",
                headers={
                    "Accept": "application/vnd.github+json",
                    "Authorization": f"Bearer {self.app_jwt()}",
                },
                **kwargs,
            )
        except httpx.HTTPError as error:
            raise AppAuthFailed(f"Could not reach GitHub: {error}") from error

    def installation_token(self, installation_id: int) -> str:
        with self._lock:
            cached = self._tokens.get(installation_id)
            if cached and cached.expires_at - RENEW_BEFORE > datetime.now(UTC):
                return cached.value
            token = self._new_token(installation_id)
            self._tokens[installation_id] = token
            return token.value

    def forget(self, installation_id: int) -> None:
        """Drops a cached token, as when the App is uninstalled."""
        with self._lock:
            self._tokens.pop(installation_id, None)

    def _new_token(self, installation_id: int) -> InstallationToken:
        url = f"{self.api_base_url}/app/installations/{installation_id}/access_tokens"
        try:
            response = self.http.post(
                url,
                headers={
                    "Accept": "application/vnd.github+json",
                    "Authorization": f"Bearer {self.app_jwt()}",
                },
            )
        except httpx.HTTPError as error:
            raise AppAuthFailed(f"Could not reach GitHub: {error}") from error
        if response.status_code != 201:
            raise AppAuthFailed(
                f"GitHub refused an installation token ({response.status_code})"
            )
        body = response.json()
        expires_at = datetime.fromisoformat(body["expires_at"].replace("Z", "+00:00"))
        return InstallationToken(body["token"], expires_at)


_app_auth: AppAuth | None = None


def get_app_auth(settings: Settings) -> AppAuth | None:
    """The shared AppAuth, or None when the App's ID or key is not set."""
    global _app_auth
    if not settings.github_app_id or not settings.github_app_private_key_path:
        return None
    if _app_auth is None:
        key = settings.github_app_private_key_path.read_text()
        _app_auth = AppAuth(settings.github_app_id, key)
    return _app_auth
