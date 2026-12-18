"""Alternative transports: recording/memory, webhook and JSONL outbox."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .dispatch import DispatchError
from .manifest import RepoRef


@dataclass(frozen=True)
class RecordedDelivery:
    repo: RepoRef
    event_type: str
    client_payload: Mapping[str, Any]


class RecordingTransport:
    """In-memory transport for tests and the offline simulator."""

    def __init__(self, failing_repos: set[str] | None = None) -> None:
        self._failing = {str(repo) for repo in (failing_repos or set())}
        self.deliveries: list[RecordedDelivery] = []

    def dispatch(
        self, repo: RepoRef, event_type: str, client_payload: Mapping[str, Any]
    ) -> None:
        self.deliveries.append(
            RecordedDelivery(repo=repo, event_type=event_type, client_payload=dict(client_payload))
        )
        if str(repo) in self._failing or repo.name in self._failing:
            raise DispatchError(repo, "simulated delivery failure")


class WebhookTransport:
    """POST the event envelope to a generic HTTP webhook URL."""

    def __init__(
        self,
        url_template: str,
        *,
        token: str | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float = 30.0,
    ) -> None:
        if not isinstance(url_template, str) or not url_template:
            raise ValueError("url_template must be a non-empty string")
        self._url_template = url_template
        self._token = token
        self._headers = dict(headers or {})
        self._timeout = timeout

    def dispatch(
        self, repo: RepoRef, event_type: str, client_payload: Mapping[str, Any]
    ) -> None:
        try:
            url = self._url_template.format(
                repo=str(repo), owner=repo.owner, name=repo.name
            )
        except (KeyError, IndexError, ValueError) as exc:
            raise DispatchError(repo, f"invalid webhook URL template: {exc}") from exc
        body = json.dumps(
            {
                "repo": str(repo),
                "event_type": event_type,
                "client_payload": dict(client_payload),
            },
            separators=(",", ":"),
        ).encode("utf-8")
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "repo-connect-webhook",
            **self._headers,
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        request = urllib.request.Request(
            url, data=body, method="POST", headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                status = getattr(response, "status", 200)
                if not 200 <= status < 300:
                    raise DispatchError(
                        repo, f"webhook returned unexpected status {status}", status=status
                    )
        except DispatchError:
            raise
        except urllib.error.HTTPError as exc:
            raise DispatchError(
                repo, f"webhook returned {exc.code}: {exc.reason}", status=exc.code
            ) from exc
        except urllib.error.URLError as exc:
            raise DispatchError(repo, f"webhook request failed: {exc.reason}") from exc
        except OSError as exc:
            raise DispatchError(repo, f"webhook request failed: {exc}") from exc


class OutboxTransport:
    """Append one JSON line per delivery to a local outbox file."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)

    @property
    def path(self) -> Path:
        return self._path

    def dispatch(
        self, repo: RepoRef, event_type: str, client_payload: Mapping[str, Any]
    ) -> None:
        record = {
            "repo": str(repo),
            "event_type": event_type,
            "client_payload": dict(client_payload),
        }
        try:
            if self._path.parent != Path(".") and not self._path.parent.exists():
                self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, separators=(",", ":"), sort_keys=True) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            raise DispatchError(repo, f"outbox write failed: {exc}") from exc
