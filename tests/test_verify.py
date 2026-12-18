from __future__ import annotations

import pytest

from repo_connect import RepoRef, Topology
from repo_connect import verify as verify_module
from repo_connect.verify import RunCheck, VerificationError, verify_event, wait_for_run

MANIFEST = """
org = "Org"

[[topics]]
name = "release"
subscribers = ["a", "b"]
"""


def test_wait_for_run_finds_and_completes(monkeypatch) -> None:
    calls = []

    def fake_get(api_url, path, token, timeout):
        calls.append(path)
        if path.endswith("/actions/runs?event=repository_dispatch&per_page=20"):
            return {
                "workflow_runs": [
                    {"id": 10, "display_title": "release evt-123", "status": "in_progress"},
                    {"id": 11, "display_title": "release other", "status": "completed"},
                ]
            }
        if path.endswith("/actions/runs/10"):
            return {
                "id": 10,
                "display_title": "release evt-123",
                "status": "completed",
                "conclusion": "success",
                "html_url": "https://example.test/run/10",
            }
        raise AssertionError(path)

    monkeypatch.setattr(verify_module, "_github_get", fake_get)
    result = wait_for_run(
        RepoRef("Org", "a"),
        "evt-123",
        token="tok",
        sleep=lambda _: None,
    )
    assert result.ok
    assert result.run_id == 10
    assert result.url == "https://example.test/run/10"
    assert len(calls) == 2


def test_wait_for_run_reports_failed_conclusion(monkeypatch) -> None:
    def fake_get(api_url, path, token, timeout):
        if "actions/runs?" in path:
            return {
                "workflow_runs": [
                    {
                        "id": 12,
                        "display_title": "release evt-9",
                        "status": "completed",
                        "conclusion": "failure",
                    }
                ]
            }
        raise AssertionError(path)

    monkeypatch.setattr(verify_module, "_github_get", fake_get)
    result = wait_for_run(
        RepoRef("Org", "a"), "evt-9", token="tok", sleep=lambda _: None
    )
    assert not result.ok
    assert result.conclusion == "failure"
    assert result.error is None


def test_wait_for_run_handles_auth_error_immediately(monkeypatch) -> None:
    def fake_get(api_url, path, token, timeout):
        raise VerificationError("GitHub API returned 403: forbidden", status=403)

    monkeypatch.setattr(verify_module, "_github_get", fake_get)
    result = wait_for_run(
        RepoRef("Org", "a"), "evt", token="tok", sleep=lambda _: None
    )
    assert not result.ok
    assert "403" in (result.error or "")


def test_verify_event_checks_all_subscribers(monkeypatch) -> None:
    def fake_wait(repo, event_id, **kwargs):
        return RunCheck(repo=repo, run_id=1, status="completed", conclusion="success")

    monkeypatch.setattr(verify_module, "wait_for_run", fake_wait)
    topology = Topology.from_toml(MANIFEST)
    results = verify_event(topology, "release", "evt-1", token="tok")
    assert [str(r.repo) for r in results] == ["Org/a", "Org/b"]
    assert all(r.ok for r in results)


def test_verify_event_rejects_empty_event_id() -> None:
    topology = Topology.from_toml(MANIFEST)
    with pytest.raises(VerificationError, match="non-empty"):
        verify_event(topology, "release", "", token="tok")
