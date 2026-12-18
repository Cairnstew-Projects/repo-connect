"""Health checks for repo-connect topology and GitHub dispatch wiring."""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .manifest import RepoRef, Topology
from .render import render_receiver_workflow

DEFAULT_API_URL = "https://api.github.com"


class GitHubReadError(RuntimeError):
    """A read-only GitHub API call failed."""

    def __init__(self, message: str, *, status: int | None = None) -> None:
        self.status = status
        super().__init__(message)


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    message: str
    details: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "ok": self.ok,
            "message": self.message,
            "details": dict(self.details),
        }


@dataclass(frozen=True)
class DoctorReport:
    org: str
    checks: tuple[Check, ...]

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "org": self.org,
            "checks": [check.to_dict() for check in self.checks],
        }


def _get_json(api_url: str, path: str, token: str, timeout: float) -> Any:
    url = f"{api_url.rstrip('/')}/{path.lstrip('/')}"
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "repo-connect-doctor",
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
        message = f"GitHub API returned {exc.code}: {detail or exc.reason}"
        raise GitHubReadError(message, status=exc.code) from exc
    except urllib.error.URLError as exc:
        raise GitHubReadError(f"request failed: {exc.reason}") from exc
    except OSError as exc:
        raise GitHubReadError(f"request failed: {exc}") from exc
    except ValueError as exc:
        raise GitHubReadError(f"invalid JSON response: {exc}") from exc


def _repo_path(repo: RepoRef) -> str:
    owner = urllib.parse.quote(repo.owner, safe="")
    name = urllib.parse.quote(repo.name, safe="")
    return f"repos/{owner}/{name}"


def _check_workflow(
    repo: RepoRef,
    topic: str,
    branch: str,
    *,
    token: str,
    api_url: str,
    timeout: float,
) -> Check:
    name = f"workflow {repo} ({topic})"
    repo_path = _repo_path(repo)
    ref = urllib.parse.quote(branch, safe="")
    try:
        listing = _get_json(
            api_url,
            f"{repo_path}/contents/.github/workflows?ref={ref}",
            token,
            timeout,
        )
    except GitHubReadError as exc:
        return Check(
            name,
            False,
            f"cannot list .github/workflows: {exc}",
            {"repo": str(repo), "topic": topic, "status": exc.status},
        )
    if not isinstance(listing, list):
        return Check(
            name,
            False,
            "unexpected contents response for .github/workflows",
            {"repo": str(repo), "topic": topic},
        )
    files = [
        item
        for item in listing
        if isinstance(item, dict)
        and item.get("type") == "file"
        and str(item.get("name", "")).endswith((".yml", ".yaml"))
    ]
    if not files:
        return Check(
            name,
            False,
            "no workflow files on default branch",
            {"repo": str(repo), "topic": topic, "branch": branch},
        )
    checked: list[str] = []
    errors: list[str] = []
    for item in files:
        workflow_path = str(item.get("path") or item.get("name"))
        try:
            file_data = _get_json(
                api_url,
                f"{repo_path}/contents/{urllib.parse.quote(workflow_path, safe='/')}?ref={ref}",
                token,
                timeout,
            )
            raw_content = file_data.get("content", "") if isinstance(file_data, dict) else ""
            text = base64.b64decode(raw_content).decode("utf-8", errors="replace")
        except (GitHubReadError, ValueError) as exc:
            errors.append(f"{workflow_path}: {exc}")
            continue
        checked.append(workflow_path)
        # Heuristic: no YAML runtime dependency; require both the event trigger
        # and the exact topic string in the workflow file.
        if "repository_dispatch" in text and topic in text:
            return Check(
                name,
                True,
                f"trigger found in {workflow_path}",
                {
                    "repo": str(repo),
                    "topic": topic,
                    "workflow": workflow_path,
                    "default_branch": branch,
                },
            )
    message = f"no workflow on {branch} contains repository_dispatch for topic {topic!r}"
    if not checked and errors:
        message = f"could not read workflow files: {'; '.join(errors)}"
    details: dict[str, Any] = {
        "repo": str(repo),
        "topic": topic,
        "branch": branch,
        "files": checked,
    }
    if errors:
        details["errors"] = errors
    return Check(name, False, message, details)


def run_doctor(
    topology: Topology,
    *,
    live: bool = False,
    token: str | None = None,
    api_url: str = DEFAULT_API_URL,
    timeout: float = 30.0,
) -> DoctorReport:
    """Run offline checks, plus read-only GitHub checks when ``live`` is true."""
    checks: list[Check] = []
    subscriber_count = sum(len(topic.subscribers) for topic in topology.topics.values())
    checks.append(
        Check(
            "manifest",
            True,
            (
                f"{len(topology.topics)} topic(s), {subscriber_count} "
                f"subscription(s) in {topology.org}"
            ),
            {
                "org": topology.org,
                "topics": list(topology.topic_names),
                "subscriptions": subscriber_count,
            },
        )
    )
    try:
        for topic in topology.topic_names:
            render_receiver_workflow(topic)
    except Exception as exc:  # noqa: BLE001 - report any render failure as a check
        checks.append(Check("render", False, str(exc)))
    else:
        checks.append(
            Check(
                "render",
                True,
                f"rendered {len(topology.topics)} receiver workflow(s)",
                {"topics": list(topology.topic_names)},
            )
        )

    if live:
        if not token:
            checks.append(
                Check(
                    "token",
                    False,
                    "no GitHub token provided; set REPO_CONNECT_TOKEN/GITHUB_TOKEN or pass --token",
                )
            )
            return DoctorReport(org=topology.org, checks=tuple(checks))
        branches: dict[RepoRef, str | None] = {}
        for topic in topology.topic_names:
            for repo in topology.subscribers_for(topic):
                if repo not in branches:
                    repo_check = f"repo {repo}"
                    try:
                        data = _get_json(
                            api_url, _repo_path(repo), token, timeout
                        )
                    except GitHubReadError as exc:
                        branches[repo] = None
                        checks.append(
                            Check(
                                repo_check,
                                False,
                                str(exc),
                                {
                                    "repo": str(repo),
                                    "status": exc.status,
                                },
                            )
                        )
                    else:
                        branch = data.get("default_branch") if isinstance(data, dict) else None
                        if isinstance(branch, str) and branch:
                            branches[repo] = branch
                            checks.append(
                                Check(
                                    repo_check,
                                    True,
                                    f"accessible (default branch {branch})",
                                    {"repo": str(repo), "default_branch": branch},
                                )
                            )
                        else:
                            branches[repo] = None
                            checks.append(
                                Check(
                                    repo_check,
                                    False,
                                    "repository response has no default_branch",
                                    {"repo": str(repo)},
                                )
                            )
                branch = branches[repo]
                if branch:
                    checks.append(
                        _check_workflow(
                            repo,
                            topic,
                            branch,
                            token=token,
                            api_url=api_url,
                            timeout=timeout,
                        )
                    )
                else:
                    checks.append(
                        Check(
                            f"workflow {repo} ({topic})",
                            False,
                            "repository not reachable or default branch unknown",
                            {"repo": str(repo), "topic": topic},
                        )
                    )
    return DoctorReport(org=topology.org, checks=tuple(checks))
