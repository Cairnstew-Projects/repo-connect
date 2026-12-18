"""Wait for subscriber Actions runs triggered by a repo-connect event."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .auth import DEFAULT_API_URL
from .manifest import RepoRef, Topology


class VerificationError(RuntimeError):
    """A read-only verification API call failed."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        self.status = status
        super().__init__(message)


@dataclass(frozen=True)
class RunCheck:
    repo: RepoRef
    run_id: int | None = None
    status: str | None = None
    conclusion: str | None = None
    url: str | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None and self.conclusion == "success"

    def to_dict(self) -> dict[str, Any]:
        return {
            "repo": str(self.repo),
            "ok": self.ok,
            "run_id": self.run_id,
            "status": self.status,
            "conclusion": self.conclusion,
            "url": self.url,
            "error": self.error,
        }


def _github_get(api_url: str, path: str, token: str, timeout: float) -> Any:
    url = f"{api_url.rstrip('/')}/{path.lstrip('/')}"
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "repo-connect-verify",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", errors="replace").strip()
        except Exception:  # pragma: no cover - defensive around error body reads
            body = ""
        detail = body
        try:
            parsed = json.loads(body)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict) and isinstance(parsed.get("message"), str):
            detail = parsed["message"]
        raise VerificationError(
            f"GitHub API returned {exc.code}: {detail or exc.reason}", status=exc.code
        ) from exc
    except urllib.error.URLError as exc:
        raise VerificationError(f"request failed: {exc.reason}") from exc
    except OSError as exc:
        raise VerificationError(f"request failed: {exc}") from exc
    except ValueError as exc:
        raise VerificationError(f"invalid JSON response: {exc}") from exc


def _repo_path(repo: RepoRef) -> str:
    owner = urllib.parse.quote(repo.owner, safe="")
    name = urllib.parse.quote(repo.name, safe="")
    return f"repos/{owner}/{name}"


def wait_for_run(
    repo: RepoRef,
    event_id: str,
    *,
    token: str,
    api_url: str = DEFAULT_API_URL,
    timeout: float = 180.0,
    poll_interval: float = 3.0,
    request_timeout: float = 30.0,
    monotonic: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> RunCheck:
    """Wait for a subscriber workflow run whose display title contains event_id."""
    deadline = monotonic() + timeout
    poll_url = (
        f"{_repo_path(repo)}/actions/runs?event=repository_dispatch&per_page=20"
    )
    last_error: str | None = None
    while True:
        try:
            data = _github_get(api_url, poll_url, token, request_timeout)
        except VerificationError as exc:
            if exc.status in (401, 403, 404):
                return RunCheck(repo=repo, error=str(exc))
            last_error = str(exc)
        else:
            runs = data.get("workflow_runs", []) if isinstance(data, dict) else []
            match = next(
                (
                    run
                    for run in runs
                    if isinstance(run, dict)
                    and event_id in str(run.get("display_title") or "")
                ),
                None,
            )
            if match is not None:
                run_id = match.get("id")
                if not isinstance(run_id, int):
                    return RunCheck(
                        repo=repo, error="workflow run has no numeric id"
                    )
                status = match.get("status")
                conclusion = match.get("conclusion")
                url = match.get("html_url")
                while status != "completed" and monotonic() < deadline:
                    sleep(poll_interval)
                    try:
                        updated = _github_get(
                            api_url,
                            f"{_repo_path(repo)}/actions/runs/{run_id}",
                            token,
                            request_timeout,
                        )
                    except VerificationError as exc:
                        last_error = str(exc)
                        continue
                    if isinstance(updated, dict):
                        status = updated.get("status")
                        conclusion = updated.get("conclusion")
                        url = updated.get("html_url") or url
                if status != "completed":
                    return RunCheck(
                        repo=repo,
                        run_id=run_id,
                        status=status,
                        conclusion=conclusion,
                        url=url,
                        error="timed out waiting for workflow run completion",
                    )
                return RunCheck(
                    repo=repo,
                    run_id=run_id,
                    status=status,
                    conclusion=conclusion,
                    url=url,
                )
        if monotonic() >= deadline:
            message = f"no workflow run found for event {event_id} on {repo}"
            if last_error:
                message += f" (last error: {last_error})"
            return RunCheck(repo=repo, error=message)
        sleep(poll_interval)


def verify_event(
    topology: Topology,
    topic: str,
    event_id: str,
    *,
    token: str,
    api_url: str = DEFAULT_API_URL,
    timeout: float = 180.0,
    poll_interval: float = 3.0,
    request_timeout: float = 30.0,
) -> tuple[RunCheck, ...]:
    """Wait for and report the subscriber runs for one event."""
    if not isinstance(event_id, str) or not event_id:
        raise VerificationError("event id must be a non-empty string")
    subscribers = topology.subscribers_for(topic)
    return tuple(
        wait_for_run(
            repo,
            event_id,
            token=token,
            api_url=api_url,
            timeout=timeout,
            poll_interval=poll_interval,
            request_timeout=request_timeout,
        )
        for repo in subscribers
    )
