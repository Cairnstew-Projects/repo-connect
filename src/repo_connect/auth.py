"""Token providers, including GitHub App installation tokens."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

DEFAULT_API_URL = "https://api.github.com"


class AuthError(RuntimeError):
    """Raised when credentials cannot be loaded or a token cannot be minted."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        self.status = status
        super().__init__(message)


class TokenProvider(Protocol):
    def token(self) -> str: ...


class StaticTokenProvider:
    def __init__(self, token: str) -> None:
        if not isinstance(token, str) or not token:
            raise AuthError("static token must be a non-empty string")
        self._token = token

    def token(self) -> str:
        return self._token


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def load_private_key(value: str) -> str:
    """Return PEM text from either PEM content or a path to a key file."""
    if not isinstance(value, str) or not value:
        raise AuthError("GitHub App private key is required")
    if "BEGIN" in value:
        return value
    path = Path(value)
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AuthError(f"cannot read GitHub App private key {path}: {exc}") from exc


def _openssl_sign(private_key: str, data: bytes) -> bytes:
    try:
        with tempfile.NamedTemporaryFile(
            "w", suffix=".pem", prefix="repo-connect-key-", delete=True
        ) as key_file:
            os.chmod(key_file.name, 0o600)
            key_file.write(private_key)
            key_file.flush()
            result = subprocess.run(
                ["openssl", "dgst", "-sha256", "-sign", key_file.name],
                input=data,
                capture_output=True,
                check=False,
            )
    except FileNotFoundError as exc:
        raise AuthError(
            "openssl executable is required to sign GitHub App JWTs "
            "(install openssl or use an action-minted token)"
        ) from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise AuthError(f"openssl signing failed: {detail}")
    return result.stdout


def make_app_jwt(
    app_id: str,
    private_key: str,
    *,
    now: int | None = None,
    signer: Callable[[str, bytes], bytes] | None = None,
) -> str:
    """Create a short-lived RS256 JWT for GitHub App authentication."""
    if not isinstance(app_id, str) or not app_id:
        raise AuthError("GitHub App id is required")
    issued_at = int(time.time() if now is None else now)
    header = {"alg": "RS256", "typ": "JWT"}
    payload = {
        "iat": issued_at - 60,
        "exp": issued_at + 540,
        "iss": app_id,
    }
    header_part = _b64url(
        json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    payload_part = _b64url(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    )
    signing_input = f"{header_part}.{payload_part}".encode("ascii")
    signing = signer or _openssl_sign
    signature = signing(private_key, signing_input)
    return f"{header_part}.{payload_part}.{_b64url(signature)}"


def _request_json(
    url: str,
    *,
    token: str | None = None,
    method: str = "GET",
    body: Mapping[str, Any] | None = None,
    timeout: float = 30.0,
) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "repo-connect",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data: bytes | None = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(dict(body), separators=(",", ":")).encode("utf-8")
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            raw_body = exc.read().decode("utf-8", errors="replace").strip()
        except Exception:  # pragma: no cover - defensive around error body reads
            raw_body = ""
        detail = raw_body
        try:
            parsed = json.loads(raw_body)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict) and isinstance(parsed.get("message"), str):
            detail = parsed["message"]
        raise AuthError(
            f"GitHub API returned {exc.code}: {detail or exc.reason}",
            status=exc.code,
        ) from exc
    except urllib.error.URLError as exc:
        raise AuthError(f"request failed: {exc.reason}") from exc
    except OSError as exc:
        raise AuthError(f"request failed: {exc}") from exc
    except ValueError as exc:
        raise AuthError(f"invalid JSON response: {exc}") from exc


def _parse_expires_at(value: Any, fallback: float) -> float:
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.timestamp()
        except ValueError:
            pass
    return fallback


class GitHubAppTokenProvider:
    """Mint and cache installation access tokens from App credentials."""

    def __init__(
        self,
        app_id: str,
        private_key: str,
        *,
        installation_id: str | None = None,
        owner: str | None = None,
        api_url: str = DEFAULT_API_URL,
        timeout: float = 30.0,
        now: Callable[[], float] = time.time,
        signer: Callable[[str, bytes], bytes] | None = None,
    ) -> None:
        if not isinstance(app_id, str) or not app_id:
            raise AuthError("GitHub App id is required")
        self._app_id = app_id
        self._private_key = load_private_key(private_key)
        self._installation_id = str(installation_id) if installation_id else None
        self._owner = owner
        self._api_url = api_url.rstrip("/")
        self._timeout = timeout
        self._now = now
        self._signer = signer
        self._token: str | None = None
        self._expires_at = 0.0

    def _app_jwt(self) -> str:
        return make_app_jwt(
            self._app_id,
            self._private_key,
            now=int(self._now()),
            signer=self._signer,
        )

    def _resolve_installation_id(self) -> str:
        if self._installation_id:
            return self._installation_id
        if not self._owner:
            raise AuthError(
                "GitHub App installation id required (or pass owner/manifest org)"
            )
        jwt = self._app_jwt()
        owner = self._owner
        attempts = [
            (f"{self._api_url}/orgs/{owner}/installation", True),
            (f"{self._api_url}/users/{owner}/installation", False),
        ]
        last_error: AuthError | None = None
        for url, is_org in attempts:
            try:
                data = _request_json(url, token=jwt, timeout=self._timeout)
            except AuthError as exc:
                last_error = exc
                if exc.status == 404 and is_org:
                    continue
                raise
            installation = data.get("id") if isinstance(data, dict) else None
            if installation is None:
                raise AuthError(f"installation response from {url} has no id")
            self._installation_id = str(installation)
            return self._installation_id
        if last_error is not None:
            raise last_error
        raise AuthError("could not resolve GitHub App installation id")

    def token(self) -> str:
        now = self._now()
        if self._token and self._expires_at > now + 60:
            return self._token
        installation_id = self._resolve_installation_id()
        jwt = self._app_jwt()
        url = f"{self._api_url}/app/installations/{installation_id}/access_tokens"
        data = _request_json(url, token=jwt, method="POST", timeout=self._timeout)
        token = data.get("token") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise AuthError("installation token response has no token")
        self._token = token
        self._expires_at = _parse_expires_at(
            data.get("expires_at") if isinstance(data, dict) else None,
            fallback=now + 3300.0,
        )
        return token
