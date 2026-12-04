from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.github_app.auth import AppAuth, AppAuthFailed

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(
    serialization.Encoding.PEM,
    serialization.PrivateFormat.PKCS8,
    serialization.NoEncryption(),
).decode()


def github(expires_in: timedelta, status: int = 201) -> tuple[httpx.Client, list]:
    calls: list[httpx.Request] = []

    def reply(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        expires = (datetime.now(UTC) + expires_in).strftime("%Y-%m-%dT%H:%M:%SZ")
        body = {"token": f"ghs_{len(calls)}", "expires_at": expires}
        return httpx.Response(status, json=body)

    return httpx.Client(transport=httpx.MockTransport(reply)), calls


def test_the_app_jwt_is_signed_with_the_key_and_short_lived() -> None:
    now = datetime(2026, 11, 25, tzinfo=UTC)
    token = AppAuth("123", PEM).app_jwt(now)

    claims = jwt.decode(
        token,
        KEY.public_key(),
        algorithms=["RS256"],
        options={"verify_exp": False, "verify_iat": False},
    )

    assert claims["iss"] == "123"
    assert claims["exp"] - claims["iat"] <= 600


def test_installation_tokens_are_reused_until_near_expiry() -> None:
    http, calls = github(timedelta(hours=1))
    auth = AppAuth("123", PEM, http=http)

    assert auth.installation_token(42) == "ghs_1"
    assert auth.installation_token(42) == "ghs_1"
    assert calls[0].url.path == "/app/installations/42/access_tokens"
    assert calls[0].headers["Authorization"].startswith("Bearer ")
    assert len(calls) == 1


def test_a_token_about_to_expire_is_renewed() -> None:
    http, calls = github(timedelta(minutes=2))
    auth = AppAuth("123", PEM, http=http)

    auth.installation_token(42)

    assert auth.installation_token(42) == "ghs_2"


def test_forgetting_an_installation_drops_its_token() -> None:
    http, calls = github(timedelta(hours=1))
    auth = AppAuth("123", PEM, http=http)
    auth.installation_token(42)

    auth.forget(42)

    assert auth.installation_token(42) == "ghs_2"


def test_a_refusal_raises() -> None:
    http, _ = github(timedelta(hours=1), status=404)

    with pytest.raises(AppAuthFailed, match="404"):
        AppAuth("123", PEM, http=http).installation_token(42)


def test_app_requests_are_signed_as_the_app() -> None:
    http, calls = github(timedelta(hours=1), status=200)

    AppAuth("123", PEM, http=http).app_request("GET", "/app/hook/deliveries")

    token = calls[0].headers["Authorization"].removeprefix("Bearer ")
    assert jwt.decode(token, KEY.public_key(), algorithms=["RS256"])["iss"] == "123"
    assert calls[0].url.path == "/app/hook/deliveries"


def test_app_requests_raise_when_github_is_unreachable() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    http = httpx.Client(transport=httpx.MockTransport(down))
    with pytest.raises(AppAuthFailed, match="Could not reach GitHub"):
        AppAuth("123", PEM, http=http).app_request("GET", "/app/hook/deliveries")
