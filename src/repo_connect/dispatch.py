"""Fan-out delivery over GitHub's repository_dispatch REST endpoint."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from .event import Event
from .manifest import RepoRef, Topology

DEFAULT_API_URL = "https://api.github.com"
DEFAULT_TIMEOUT = 30.0
API_VERSION = "2022-11-28"


class DispatchError(RuntimeError):
    """A single repository dispatch request failed."""

    def __init__(self, repo: RepoRef, message: str, *, status: int | None = None) -> None:
        self.repo = repo
        self.message = message
        self.status = status
        super().__init__(f"{repo}: {message}")


class Transport(Protocol):
    """Minimal delivery seam; swap in a fake for tests or another backend."""

    def dispatch(
        self, repo: RepoRef, event_type: str, client_payload: Mapping[str, Any]
    ) -> None: ...


class GitHubTransport:
    """POST ``/repos/{owner}/{repo}/dispatches`` using only the standard library."""

    def __init__(
        self,
        token: str,
        *,
        api_url: str = DEFAULT_API_URL,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        if not isinstance(token, str) or not token:
            raise ValueError("GitHub token must be a non-empty string")
        self._token = token
        self._api_url = api_url.rstrip("/")
        self._timeout = timeout

    def dispatch(
        self, repo: RepoRef, event_type: str, client_payload: Mapping[str, Any]
    ) -> None:
        url = f"{self._api_url}/repos/{repo.owner}/{repo.name}/dispatches"
        body = json.dumps(
            {"event_type": event_type, "client_payload": dict(client_payload)},
            separators=(",", ":"),
        ).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self._token}",
                "Content-Type": "application/json",
                "User-Agent": "repo-connect",
                "X-GitHub-Api-Version": API_VERSION,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                status = getattr(response, "status", 204)
                if status not in (200, 201, 202, 204):
                    raise DispatchError(
                        repo, f"unexpected GitHub API status {status}", status=status
                    )
        except DispatchError:
            raise
        except urllib.error.HTTPError as exc:
            message = _http_error_message(exc)
            raise DispatchError(repo, message, status=exc.code) from exc
        except urllib.error.URLError as exc:
            raise DispatchError(repo, f"request failed: {exc.reason}") from exc
        except OSError as exc:
            raise DispatchError(repo, f"request failed: {exc}") from exc


def _http_error_message(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8", errors="replace").strip()
    except Exception:  # pragma: no cover - defensive around error body reads
        body = ""
    message = body
    try:
        parsed = json.loads(body)
    except (TypeError, ValueError):
        parsed = None
    if isinstance(parsed, dict) and isinstance(parsed.get("message"), str):
        message = parsed["message"]
    detail = message or str(exc.reason)
    return f"GitHub API returned {exc.code}: {detail}"


@dataclass(frozen=True)
class DeliveryResult:
    repo: RepoRef
    status: int | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass(frozen=True)
class PublishResult:
    event: Event
    deliveries: tuple[DeliveryResult, ...]

    @property
    def ok(self) -> bool:
        return all(delivery.ok for delivery in self.deliveries)

    @property
    def failures(self) -> tuple[DeliveryResult, ...]:
        return tuple(delivery for delivery in self.deliveries if not delivery.ok)

    @property
    def delivered_to(self) -> tuple[RepoRef, ...]:
        return tuple(delivery.repo for delivery in self.deliveries if delivery.ok)

    def raise_for_failures(self) -> None:
        if not self.ok:
            raise PublishError(self)


class PublishError(RuntimeError):
    """At least one subscriber rejected or missed a dispatch."""

    def __init__(self, result: PublishResult) -> None:
        self.result = result
        details = "; ".join(f"{d.repo}: {d.error}" for d in result.failures)
        super().__init__(
            f"{len(result.failures)} of {len(result.deliveries)} deliveries failed: {details}"
        )


def publish(topology: Topology, event: Event, *, transport: Transport) -> PublishResult:
    """Fan ``event`` out to every subscriber of ``event.topic``.

    Every subscriber is attempted even if an earlier one fails; inspect
    ``PublishResult.failures`` (or call ``raise_for_failures``). The same
    envelope and event id are sent to all subscribers.
    """
    subscribers = topology.subscribers_for(event.topic)
    client_payload = event.to_client_payload()
    deliveries: list[DeliveryResult] = []
    for repo in subscribers:
        try:
            transport.dispatch(repo, event.topic, client_payload)
        except DispatchError as exc:
            deliveries.append(DeliveryResult(repo=repo, status=exc.status, error=exc.message))
        except Exception as exc:  # noqa: BLE001 - isolate per-target failures
            deliveries.append(
                DeliveryResult(repo=repo, error=f"{type(exc).__name__}: {exc}")
            )
        else:
            deliveries.append(DeliveryResult(repo=repo))
    return PublishResult(event=event, deliveries=tuple(deliveries))
