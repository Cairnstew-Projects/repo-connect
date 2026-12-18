from __future__ import annotations

import base64
import json

from repo_connect import Topology
from repo_connect import doctor as doctor_module
from repo_connect.doctor import Check, GitHubReadError, run_doctor

MANIFEST = """
org = "Org"

[[topics]]
name = "release"
subscribers = ["sub"]
"""


def test_offline_doctor_passes() -> None:
    topology = Topology.from_toml(MANIFEST)
    report = run_doctor(topology)
    assert report.ok
    assert [check.name for check in report.checks] == ["manifest", "render"]
    data = report.to_dict()
    assert data["ok"] is True
    assert data["org"] == "Org"
    json.dumps(data)


def test_live_doctor_requires_token() -> None:
    topology = Topology.from_toml(MANIFEST)
    report = run_doctor(topology, live=True, token=None)
    assert not report.ok
    assert report.checks[-1].name == "token"
    assert report.checks[-1].ok is False


def test_live_doctor_checks_repo_and_workflow(monkeypatch) -> None:
    topology = Topology.from_toml(MANIFEST)
    calls = []
    workflow_text = "on:\n  repository_dispatch:\n    types: [release]\n"
    encoded = base64.b64encode(workflow_text.encode()).decode()

    def fake_get_json(api_url, path, token, timeout):
        calls.append(path)
        if path == "repos/Org/sub":
            return {"default_branch": "main"}
        if path == "installation/repositories?per_page=100":
            return {"repositories": [{"full_name": "Org/sub"}], "total_count": 1}
        if path == "repos/Org/sub/contents/.github/workflows?ref=main":
            return [
                {
                    "type": "file",
                    "name": "on-release.yml",
                    "path": ".github/workflows/on-release.yml",
                }
            ]
        if path == "repos/Org/sub/contents/.github/workflows/on-release.yml?ref=main":
            return {"content": encoded}
        raise AssertionError(f"unexpected path: {path}")

    monkeypatch.setattr(doctor_module, "_get_json", fake_get_json)
    report = run_doctor(
        topology, live=True, token="tok", api_url="https://example.test"
    )
    assert report.ok
    assert any(check.name == "repo Org/sub" and check.ok for check in report.checks)
    workflow_check = next(
        check for check in report.checks if check.name == "workflow Org/sub (release)"
    )
    assert workflow_check.ok
    assert workflow_check.details["workflow"] == ".github/workflows/on-release.yml"
    assert len(calls) == 4
    installation = next(c for c in report.checks if c.name == "installation")
    assert installation.ok
    assert installation.details["covered"] == ["Org/sub"]


def test_live_doctor_reports_missing_topic_match(monkeypatch) -> None:
    topology = Topology.from_toml(MANIFEST)
    encoded = base64.b64encode(b"on: repository_dispatch\ntypes: [other]\n").decode()

    def fake_get_json(api_url, path, token, timeout):
        if path == "repos/Org/sub":
            return {"default_branch": "main"}
        if path == "installation/repositories?per_page=100":
            return {"repositories": [{"full_name": "Org/sub"}], "total_count": 1}
        if "contents/.github/workflows?" in path:
            return [
                {
                    "type": "file",
                    "name": "on-other.yml",
                    "path": ".github/workflows/on-other.yml",
                }
            ]
        return {"content": encoded}

    monkeypatch.setattr(doctor_module, "_get_json", fake_get_json)
    report = run_doctor(topology, live=True, token="tok")
    assert not report.ok
    check = next(c for c in report.checks if c.name == "workflow Org/sub (release)")
    assert check.ok is False
    assert check.details["files"] == [".github/workflows/on-other.yml"]


def test_live_doctor_reports_unreachable_repo(monkeypatch) -> None:
    topology = Topology.from_toml(MANIFEST)

    def fake_get_json(api_url, path, token, timeout):
        raise GitHubReadError("GitHub API returned 404: Not Found", status=404)

    monkeypatch.setattr(doctor_module, "_get_json", fake_get_json)
    report = run_doctor(topology, live=True, token="tok")
    assert not report.ok
    repo_check = next(c for c in report.checks if c.name == "repo Org/sub")
    assert repo_check.ok is False
    assert repo_check.details["status"] == 404
    workflow_check = next(
        c for c in report.checks if c.name == "workflow Org/sub (release)"
    )
    assert workflow_check.ok is False


def test_doctor_report_serialises_checks() -> None:
    report = doctor_module.DoctorReport(
        org="Org", checks=(Check("x", True, "fine", {"a": 1}),)
    )
    assert report.to_dict() == {
        "ok": True,
        "org": "Org",
        "checks": [{"name": "x", "ok": True, "message": "fine", "details": {"a": 1}}],
    }


def test_doctor_reports_cross_org_scope() -> None:
    topology = Topology.from_toml(
        'org = "Org"\n[[topics]]\nname = "x"\nsubscribers = ["sub", "Other/repo"]\n'
    )
    report = run_doctor(topology)
    scope = next(c for c in report.checks if c.name == "scope")
    assert scope.ok
    assert scope.details["cross_org"] == ["Other/repo"]


def test_live_doctor_reports_missing_installation_coverage(monkeypatch) -> None:
    topology = Topology.from_toml(MANIFEST)

    def fake_get_json(api_url, path, token, timeout):
        if path == "repos/Org/sub":
            return {"default_branch": "main"}
        if path == "installation/repositories?per_page=100":
            return {"repositories": [{"full_name": "Org/other"}], "total_count": 1}
        if "contents/.github/workflows?" in path:
            return [{"type": "file", "name": "w.yml", "path": ".github/workflows/w.yml"}]
        return {"content": base64.b64encode(b"repository_dispatch release").decode()}

    monkeypatch.setattr(doctor_module, "_get_json", fake_get_json)
    report = run_doctor(topology, live=True, token="tok")
    assert not report.ok
    check = next(c for c in report.checks if c.name == "installation")
    assert check.ok is False
    assert check.details["missing"] == ["Org/sub"]


def test_check_local_workflows(tmp_path) -> None:
    topology = Topology.from_toml(MANIFEST)
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "on-release.yml").write_text(
        "on:\n  repository_dispatch:\n    types: [release]\n", encoding="utf-8"
    )
    report = doctor_module.check_local_workflows(topology, workflows)
    assert report.ok
    assert [c.name for c in report.checks] == ["workflow-dir", "workflow release"]

    (workflows / "on-release.yml").write_text(
        "on:\n  repository_dispatch:\n    types: [other]\n", encoding="utf-8"
    )
    report = doctor_module.check_local_workflows(topology, workflows)
    assert not report.ok
    assert report.checks[1].name == "workflow release"
    assert report.checks[1].ok is False

    missing = doctor_module.check_local_workflows(topology, tmp_path / "nope")
    assert not missing.ok
    assert missing.checks[0].name == "workflow-dir"
