"""Fan-out delivery over GitHub's repository_dispatch REST endpoint."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Protocol

from .event import Event
from .eventschema import validate_event_data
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
        retries: int = 2,
        backoff: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not isinstance(token, str) or not token:
            raise ValueError("GitHub token must be a non-empty string")
        if retries < 0:
            raise ValueError("retries must be >= 0")
        if backoff < 0:
            raise ValueError("backoff must be >= 0")
        self._token = token
        self._api_url = api_url.rstrip("/")
        self._timeout = timeout
        self._retries = retries
        self._backoff = backoff
        self._sleep = sleep

    def dispatch(
        self, repo: RepoRef, event_type: str, client_payload: Mapping[str, Any]
    ) -> None:
        url = f"{self._api_url}/repos/{repo.owner}/{repo.name}/dispatches"
        body = json.dumps(
            {"event_type": event_type, "client_payload": dict(client_payload)},
            separators=(",", ":"),
        ).encode("utf-8")
        attempt = 0
        while True:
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
                return
            except DispatchError:
                raise
            except urllib.error.HTTPError as exc:
                retryable = exc.code in (429, 500, 502, 503, 504)
                if retryable and attempt < self._retries:
                    delay = _retry_delay(exc, attempt, self._backoff)
                    self._sleep(delay)
                    attempt += 1
                    continue
                message = _http_error_message(exc)
                raise DispatchError(repo, message, status=exc.code) from exc
            except urllib.error.URLError as exc:
                if attempt < self._retries:
                    self._sleep(self._backoff * (2**attempt))
                    attempt += 1
                    continue
                raise DispatchError(repo, f"request failed: {exc.reason}") from exc
            except OSError as exc:
                raise DispatchError(repo, f"request failed: {exc}") from exc


def _retry_delay(
    exc: urllib.error.HTTPError, attempt: int, backoff: float
) -> float:
    retry_after: float | None = None
    if exc.headers is not None:
        raw = exc.headers.get("Retry-After")
        if isinstance(raw, str):
            try:
                retry_after = max(0.0, float(raw))
            except ValueError:
                retry_after = None
    if retry_after is not None:
        return retry_after
    return backoff * (2.0**attempt)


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


def publish(
    topology: Topology,
    event: Event,
    *,
    transport: Transport,
    max_workers: int = 1,
) -> PublishResult:
    """Fan ``event`` out to every subscriber of ``event.topic``.

    Every subscriber is attempted even if an earlier one fails; inspect
    ``PublishResult.failures`` (or call ``raise_for_failures``). The same
    envelope and event id are sent to all subscribers. ``max_workers > 1``
    dispatches with a bounded thread pool while preserving manifest order in
    the returned deliveries.
    """
    if max_workers < 1:
        raise ValueError("max_workers must be >= 1")
    subscribers = topology.subscribers_for(event.topic)
    topic_def = topology.topics[event.topic]
    validate_event_data(topic_def.schema, event.data)
    client_payload = event.to_client_payload()

    def deliver(repo: RepoRef) -> DeliveryResult:
        try:
            transport.dispatch(repo, event.topic, client_payload)
        except DispatchError as exc:
            return DeliveryResult(repo=repo, status=exc.status, error=exc.message)
        except Exception as exc:  # noqa: BLE001 - isolate per-target failures
            return DeliveryResult(
                repo=repo, error=f"{type(exc).__name__}: {exc}"
            )
        return DeliveryResult(repo=repo)

    if max_workers > 1 and len(subscribers) > 1:
        with ThreadPoolExecutor(max_workers=min(max_workers, len(subscribers))) as pool:
            deliveries = list(pool.map(deliver, subscribers))
    else:
        deliveries = [deliver(repo) for repo in subscribers]
    return PublishResult(event=event, deliveries=tuple(deliveries))
