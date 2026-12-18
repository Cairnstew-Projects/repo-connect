from __future__ import annotations

import base64
import json

import pytest

from repo_connect import auth as auth_module
from repo_connect.auth import (
    AuthError,
    GitHubAppTokenProvider,
    StaticTokenProvider,
    load_private_key,
    make_app_jwt,
)


def _decode_b64url(part: str) -> dict:
    padded = part + "=" * (-len(part) % 4)
    return json.loads(base64.urlsafe_b64decode(padded))


def test_make_app_jwt_shape_and_claims() -> None:
    seen = {}

    def signer(private_key: str, data: bytes) -> bytes:
        seen["key"] = private_key
        seen["data"] = data
        return b"signature"

    token = make_app_jwt("12345", "-----BEGIN KEY-----", now=1_700_000_000, signer=signer)
    header_part, payload_part, signature_part = token.split(".")
    header = _decode_b64url(header_part)
    payload = _decode_b64url(payload_part)
    assert header == {"alg": "RS256", "typ": "JWT"}
    assert payload == {
        "iat": 1_700_000_000 - 60,
        "exp": 1_700_000_000 + 540,
        "iss": "12345",
    }
    assert signature_part == base64.urlsafe_b64encode(b"signature").rstrip(b"=").decode()
    assert seen["key"] == "-----BEGIN KEY-----"
    assert seen["data"] == f"{header_part}.{payload_part}".encode()


def test_load_private_key_accepts_pem_or_path(tmp_path) -> None:
    assert load_private_key("-----BEGIN KEY-----") == "-----BEGIN KEY-----"
    key_path = tmp_path / "app.pem"
    key_path.write_text("-----BEGIN KEY-----", encoding="utf-8")
    assert load_private_key(str(key_path)) == "-----BEGIN KEY-----"
    with pytest.raises(AuthError, match="cannot read"):
        load_private_key(str(tmp_path / "missing.pem"))
    with pytest.raises(AuthError):
        load_private_key("")


def test_static_token_provider() -> None:
    assert StaticTokenProvider("abc").token() == "abc"
    with pytest.raises(AuthError):
        StaticTokenProvider("")


def test_app_provider_discovers_installation_and_caches(monkeypatch) -> None:
    calls = []
    now = [1_700_000_000.0]

    def fake_request_json(url, *, token=None, method="GET", body=None, timeout=30.0):
        calls.append((url, token, method, body))
        if url.endswith("/orgs/Org/installation"):
            return {"id": 777}
        if url.endswith("/app/installations/777/access_tokens"):
            assert method == "POST"
            return {"token": "ghs_install", "expires_at": "2023-11-14T23:13:20Z"}
        raise AssertionError(url)

    monkeypatch.setattr(auth_module, "_request_json", fake_request_json)
    provider = GitHubAppTokenProvider(
        "12345",
        "-----BEGIN KEY-----",
        owner="Org",
        api_url="https://example.test/api",
        now=lambda: now[0],
        signer=lambda key, data: b"sig",
    )
    assert provider.token() == "ghs_install"
    assert provider.token() == "ghs_install"  # cached, no extra POST
    assert len(calls) == 2
    assert calls[0][0] == "https://example.test/api/orgs/Org/installation"
    assert calls[1][0] == "https://example.test/api/app/installations/777/access_tokens"
    assert calls[1][1].count(".") == 2  # app JWT


def test_app_provider_falls_back_to_user_installation(monkeypatch) -> None:
    def fake_request_json(url, *, token=None, method="GET", body=None, timeout=30.0):
        if url.endswith("/orgs/User/installation"):
            raise AuthError("GitHub API returned 404: Not Found", status=404)
        if url.endswith("/users/User/installation"):
            return {"id": 42}
        if url.endswith("/app/installations/42/access_tokens"):
            return {"token": "ghs_user"}
        raise AssertionError(url)

    monkeypatch.setattr(auth_module, "_request_json", fake_request_json)
    provider = GitHubAppTokenProvider(
        "1",
        "-----BEGIN KEY-----",
        owner="User",
        now=lambda: 1_700_000_000.0,
        signer=lambda key, data: b"sig",
    )
    assert provider.token() == "ghs_user"


def test_app_provider_requires_installation_or_owner() -> None:
    provider = GitHubAppTokenProvider(
        "1",
        "-----BEGIN KEY-----",
        signer=lambda key, data: b"sig",
    )
    with pytest.raises(AuthError, match="installation id required"):
        provider.token()
