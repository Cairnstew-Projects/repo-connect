from __future__ import annotations

import json
from pathlib import Path

from repo_connect import cli

MANIFEST = """
org = "Org"

[[topics]]
name = "release"
subscribers = ["a", "b"]
"""


def _write_manifest(tmp_path):
    path = tmp_path / "repo-connect.toml"
    path.write_text(MANIFEST, encoding="utf-8")
    return path


def test_validate_topics_and_render(tmp_path, capsys) -> None:
    path = _write_manifest(tmp_path)

    assert cli.main(["validate", "--manifest", str(path)]) == 0
    assert "2 subscription(s) in org Org" in capsys.readouterr().out

    assert cli.main(["--manifest", str(path), "topics"]) == 0
    assert "release\tOrg/a, Org/b" in capsys.readouterr().out

    assert cli.main(["render", "release", "--manifest", str(path)]) == 0
    out = capsys.readouterr().out
    assert "repository_dispatch" in out
    assert '- "release"' in out


def test_invalid_manifest_returns_2(tmp_path, capsys) -> None:
    path = tmp_path / "bad.toml"
    path.write_text("org = [", encoding="utf-8")
    assert cli.main(["validate", "--manifest", str(path)]) == 2
    assert "invalid TOML" in capsys.readouterr().err


def test_publish_dry_run(tmp_path, capsys) -> None:
    path = _write_manifest(tmp_path)
    code = cli.main(
        [
            "publish",
            "release",
            "--manifest",
            str(path),
            "--payload",
            '{"version": "1.0"}',
            "--source",
            "Org/a",
            "--dry-run",
        ]
    )
    assert code == 0
    output = json.loads(capsys.readouterr().out)
    assert output["event_type"] == "release"
    assert output["targets"] == ["Org/a", "Org/b"]
    assert output["client_payload"]["topic"] == "release"
    assert output["client_payload"]["source"] == "Org/a"
    assert output["client_payload"]["data"] == {"version": "1.0"}


def test_publish_reads_payload_file_and_stdin(tmp_path, monkeypatch, capsys) -> None:
    path = _write_manifest(tmp_path)
    payload_file = tmp_path / "payload.json"
    payload_file.write_text('{"n": 1}', encoding="utf-8")
    assert (
        cli.main(
            [
                "publish",
                "release",
                "--manifest",
                str(path),
                "--payload",
                f"@{payload_file}",
                "--dry-run",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["client_payload"]["data"] == {"n": 1}

    monkeypatch.setattr("sys.stdin", __import__("io").StringIO('{"n": 2}'))
    assert (
        cli.main(
            ["publish", "release", "--manifest", str(path), "--payload", "-", "--dry-run"]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["client_payload"]["data"] == {"n": 2}


def test_publish_missing_token(tmp_path, monkeypatch, capsys) -> None:
    path = _write_manifest(tmp_path)
    monkeypatch.delenv("REPO_CONNECT_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert cli.main(["publish", "release", "--manifest", str(path)]) == 2
    assert "no GitHub token" in capsys.readouterr().err


def test_publish_reports_deliveries(tmp_path, monkeypatch, capsys) -> None:
    path = _write_manifest(tmp_path)

    class FakeTransport:
        def __init__(self, token: str, **kwargs) -> None:
            assert token == "tok"

        def dispatch(self, repo, event_type, client_payload) -> None:
            if repo.name == "b":
                from repo_connect import DispatchError

                raise DispatchError(repo, "nope", status=403)

    monkeypatch.setattr(cli, "GitHubTransport", FakeTransport)
    code = cli.main(
        [
            "publish",
            "release",
            "--manifest",
            str(path),
            "--token",
            "tok",
            "--payload",
            "{}",
        ]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert "ok   Org/a" in captured.out
    assert "fail Org/b: nope" in captured.err


def test_publish_all_success(tmp_path, monkeypatch, capsys) -> None:
    path = _write_manifest(tmp_path)
    seen = []

    class FakeTransport:
        def __init__(self, token: str, **kwargs) -> None:
            pass

        def dispatch(self, repo, event_type, client_payload) -> None:
            seen.append(str(repo))

    monkeypatch.setattr(cli, "GitHubTransport", FakeTransport)
    assert cli.main(["publish", "release", "--manifest", str(path), "--token", "tok"]) == 0
    assert seen == ["Org/a", "Org/b"]
    assert "ok   Org/a" in capsys.readouterr().out


def test_validate_and_topics_json(tmp_path, capsys) -> None:
    path = _write_manifest(tmp_path)
    assert cli.main(["validate", "--manifest", str(path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is True
    assert data["org"] == "Org"
    assert data["topics"] == [{"name": "release", "subscribers": ["Org/a", "Org/b"]}]
    assert data["subscription_count"] == 2

    assert cli.main(["topics", "--manifest", str(path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["org"] == "Org"
    assert data["topics"][0]["name"] == "release"


def test_render_all_output_dir(tmp_path, capsys) -> None:
    manifest = tmp_path / "repo-connect.toml"
    manifest.write_text(
        'org = "Org"\n[[topics]]\nname = "release"\nsubscribers = ["a"]\n'
        '[[topics]]\nname = "issue:opened"\nsubscribers = ["b"]\n',
        encoding="utf-8",
    )
    out_dir = tmp_path / "workflows"
    assert cli.main(
        ["render", "--all", "--manifest", str(manifest), "--output-dir", str(out_dir)]
    ) == 0
    printed = capsys.readouterr().out.splitlines()
    assert [Path(p).name for p in printed] == [
        "on-release.yml",
        "on-issue-opened.yml",
    ]
    release = (out_dir / "on-release.yml").read_text(encoding="utf-8")
    assert '- "release"' in release
    assert 'run-name: "release ${{ github.event.client_payload.id }}"' in release
    issue = (out_dir / "on-issue-opened.yml").read_text(encoding="utf-8")
    assert '- "issue:opened"' in issue


def test_render_all_json_and_errors(tmp_path, capsys) -> None:
    path = _write_manifest(tmp_path)
    assert cli.main(["render", "--all", "--manifest", str(path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["workflows"][0]["topic"] == "release"
    assert data["workflows"][0]["path"] == "on-release.yml"
    assert "repository_dispatch" in data["workflows"][0]["workflow"]

    assert cli.main(["render", "--manifest", str(path)]) == 2
    assert "requires TOPIC or --all" in capsys.readouterr().err
    assert cli.main(["render", "release", "--all", "--manifest", str(path)]) == 2
    assert "not both" in capsys.readouterr().err


def test_publish_event_id_and_json(tmp_path, monkeypatch, capsys) -> None:
    path = _write_manifest(tmp_path)

    class FakeTransport:
        def __init__(self, token: str, **kwargs) -> None:
            pass

        def dispatch(self, repo, event_type, client_payload) -> None:
            pass

    monkeypatch.setattr(cli, "GitHubTransport", FakeTransport)
    assert cli.main(
        [
            "publish",
            "release",
            "--manifest",
            str(path),
            "--token",
            "tok",
            "--event-id",
            "evt-fixed",
            "--json",
        ]
    ) == 0
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    assert data["ok"] is True
    assert data["event"]["id"] == "evt-fixed"
    assert [d["repo"] for d in data["deliveries"]] == ["Org/a", "Org/b"]
    assert all(d["ok"] for d in data["deliveries"])
    assert captured.err == ""

    assert cli.main(
        ["publish", "release", "--manifest", str(path), "--token", "tok", "--event-id", "evt-2"]
    ) == 0
    human = capsys.readouterr()
    assert "event id: evt-2" in human.out
    assert "ok   Org/a" in human.out

    assert cli.main(
        ["publish", "release", "--manifest", str(path), "--dry-run", "--event-id", "evt-3"]
    ) == 0
    dry = json.loads(capsys.readouterr().out)
    assert dry["event_id"] == "evt-3"
    assert dry["client_payload"]["id"] == "evt-3"


def test_doctor_offline_json_and_missing_live_token(tmp_path, monkeypatch, capsys) -> None:
    path = _write_manifest(tmp_path)
    assert cli.main(["doctor", "--manifest", str(path)]) == 0
    out = capsys.readouterr().out
    assert "ok   manifest:" in out
    assert "ok   render:" in out

    assert cli.main(["doctor", "--manifest", str(path), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is True
    assert [check["name"] for check in data["checks"]] == ["manifest", "render"]

    monkeypatch.delenv("REPO_CONNECT_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert cli.main(["doctor", "--manifest", str(path), "--live"]) == 2
    assert "doctor --live requires a GitHub token" in capsys.readouterr().err


def test_doctor_live_uses_report(tmp_path, monkeypatch, capsys) -> None:
    path = _write_manifest(tmp_path)

    def fake_doctor(topology, *, live=False, token=None, api_url=""):
        from repo_connect.doctor import Check, DoctorReport

        assert live is True
        assert token == "tok"
        return DoctorReport("Org", (Check("repo Org/a", True, "accessible"),))

    monkeypatch.setattr(cli, "run_doctor", fake_doctor)
    assert cli.main(["doctor", "--manifest", str(path), "--live", "--token", "tok"]) == 0
    assert "ok   repo Org/a: accessible" in capsys.readouterr().out


def test_remote_manifest_flags(tmp_path, monkeypatch, capsys) -> None:
    from repo_connect import Topology

    captured = {}

    def fake_from_github(
        cls,
        repo,
        path="repo-connect.toml",
        ref="main",
        *,
        token=None,
        api_url="",
        timeout=30.0,
    ):
        captured.update(
            repo=repo, path=path, ref=ref, token=token, api_url=api_url
        )
        return Topology.from_toml('org = "Org"\n[[topics]]\nname = "x"\nsubscribers = ["a"]\n')

    monkeypatch.setattr(Topology, "from_github", classmethod(fake_from_github))
    assert (
        cli.main(
            [
                "validate",
                "--manifest-repo",
                "Org/config",
                "--manifest-ref",
                "dev",
                "--manifest-path",
                "cfg/repo-connect.toml",
                "--json",
            ]
        )
        == 0
    )
    assert captured["repo"] == "Org/config"
    assert captured["ref"] == "dev"
    assert captured["path"] == "cfg/repo-connect.toml"
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_publish_uses_app_token_when_no_static_token(tmp_path, monkeypatch, capsys) -> None:
    path = _write_manifest(tmp_path)
    seen = {}

    class FakeAppProvider:
        def __init__(self, app_id, private_key, *, installation_id=None, owner=None, api_url=""):
            seen["init"] = (app_id, private_key, installation_id, owner)

        def token(self):
            return "ghs_app_token"

    class FakeTransport:
        def __init__(self, token: str, **kwargs) -> None:
            seen["token"] = token

        def dispatch(self, repo, event_type, client_payload) -> None:
            pass

    monkeypatch.setattr(cli, "GitHubAppTokenProvider", FakeAppProvider)
    monkeypatch.setattr(cli, "GitHubTransport", FakeTransport)
    monkeypatch.delenv("REPO_CONNECT_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert cli.main(
        [
            "publish",
            "release",
            "--manifest",
            str(path),
            "--app-id",
            "123",
            "--app-private-key",
            "-----BEGIN KEY-----",
            "--installation-id",
            "999",
            "--json",
        ]
    ) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    assert seen["init"] == ("123", "-----BEGIN KEY-----", "999", "Org")
    assert seen["token"] == "ghs_app_token"


def test_verify_cli_json_and_human(tmp_path, monkeypatch, capsys) -> None:
    from repo_connect import RepoRef, RunCheck

    path = _write_manifest(tmp_path)
    records = [
        RunCheck(RepoRef("Org", "a"), run_id=1, status="completed", conclusion="success", url="https://u/1"),
        RunCheck(RepoRef("Org", "b"), run_id=2, status="completed", conclusion="failure", url="https://u/2"),
    ]

    def fake_verify(topology, topic, event_id, **kwargs):
        assert (topic, event_id) == ("release", "evt-1")
        return tuple(records)

    monkeypatch.setattr(cli, "verify_event", fake_verify)
    assert cli.main(
        [
            "verify",
            "release",
            "--event-id",
            "evt-1",
            "--manifest",
            str(path),
            "--token",
            "tok",
            "--json",
        ]
    ) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is False
    assert data["event_id"] == "evt-1"
    assert [r["ok"] for r in data["runs"]] == [True, False]

    assert cli.main(
        ["verify", "release", "--event-id", "evt-1", "--manifest", str(path), "--token", "tok"]
    ) == 1
    captured = capsys.readouterr()
    assert "ok   Org/a: run 1 https://u/1" in captured.out
    assert "fail Org/b: failure" in captured.err


def test_publish_wait_and_json(tmp_path, monkeypatch, capsys) -> None:
    from repo_connect import RepoRef, RunCheck

    path = _write_manifest(tmp_path)
    seen = {}

    class FakeTransport:
        def __init__(self, token: str, **kwargs) -> None:
            pass

        def dispatch(self, repo, event_type, client_payload) -> None:
            pass

    def fake_verify(topology, topic, event_id, **kwargs):
        seen["event_id"] = event_id
        return (
            RunCheck(RepoRef("Org", "a"), run_id=5, status="completed", conclusion="success", url="https://u/5"),
            RunCheck(RepoRef("Org", "b"), run_id=6, status="completed", conclusion="success", url="https://u/6"),
        )

    monkeypatch.setattr(cli, "GitHubTransport", FakeTransport)
    monkeypatch.setattr(cli, "verify_event", fake_verify)
    assert cli.main(
        [
            "publish", "release", "--manifest", str(path), "--token", "tok",
            "--event-id", "evt-wait", "--wait", "--json",
        ]
    ) == 0
    data = json.loads(capsys.readouterr().out)
    assert seen["event_id"] == "evt-wait"
    assert data["ok"] is True
    assert [r["repo"] for r in data["verification"]["runs"]] == ["Org/a", "Org/b"]

    assert cli.main(
        [
            "publish", "release", "--manifest", str(path), "--token", "tok",
            "--event-id", "evt-wait2", "--wait",
        ]
    ) == 0
    out = capsys.readouterr().out
    assert "verified Org/a: run 5 https://u/5" in out


def test_init_schema_and_route(tmp_path, capsys) -> None:
    manifest = tmp_path / "nested" / "repo-connect.toml"
    assert cli.main(["init", "--manifest", str(manifest), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["path"] == str(manifest)
    assert manifest.exists()
    assert cli.main(["validate", "--manifest", str(manifest)]) == 0
    assert cli.main(["init", "--manifest", str(manifest)]) == 2
    assert "already exists" in capsys.readouterr().err
    assert cli.main(["init", "--manifest", str(manifest), "--force"]) == 0
    capsys.readouterr()

    assert cli.main(["schema"]) == 0
    generated = json.loads(capsys.readouterr().out)
    checked_in = json.loads(
        (Path(__file__).resolve().parents[1] / "schema" / "repo-connect.schema.json").read_text()
    )
    assert generated == checked_in

    path = _write_manifest(tmp_path)
    assert cli.main(["route", "release", "--manifest", str(path), "--json"]) == 0
    route = json.loads(capsys.readouterr().out)
    assert route == {"org": "Org", "subscribers": ["Org/a", "Org/b"], "topic": "release"}
    assert cli.main(["route", "release", "--manifest", str(path)]) == 0
    assert "release ->\n  Org/a\n  Org/b" in capsys.readouterr().out


def test_publish_report_file(tmp_path, monkeypatch, capsys) -> None:
    path = _write_manifest(tmp_path)
    report_path = tmp_path / "out" / "receipt.json"

    class FakeTransport:
        def __init__(self, token: str, **kwargs) -> None:
            pass

        def dispatch(self, repo, event_type, client_payload) -> None:
            pass

    monkeypatch.setattr(cli, "GitHubTransport", FakeTransport)
    assert cli.main(
        [
            "publish", "release", "--manifest", str(path), "--token", "tok",
            "--event-id", "evt-report", "--max-workers", "2",
            "--report", str(report_path),
        ]
    ) == 0
    capsys.readouterr()
    report = json.loads(report_path.read_text())
    assert report["ok"] is True
    assert report["event"]["id"] == "evt-report"
    assert [d["repo"] for d in report["deliveries"]] == ["Org/a", "Org/b"]


def test_check_workflows_cli(tmp_path, capsys) -> None:
    manifest = _write_manifest(tmp_path)
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "on-release.yml").write_text(
        "on:\n  repository_dispatch:\n    types: [release]\n", encoding="utf-8"
    )
    assert cli.main(
        ["check-workflows", "--manifest", str(manifest), "--dir", str(workflows), "--json"]
    ) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is True
    assert data["checks"][1]["name"] == "workflow release"


def test_simulate_cli(tmp_path, capsys) -> None:
    path = _write_manifest(tmp_path)
    assert cli.main(
        [
            "simulate", "release", "--manifest", str(path),
            "--payload", '{"v": 1}', "--event-id", "sim-1", "--json",
        ]
    ) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is True
    assert data["event"]["id"] == "sim-1"
    assert [d["repo"] for d in data["simulated"]] == ["Org/a", "Org/b"]

    assert cli.main(
        ["simulate", "release", "--manifest", str(path), "--fail-repo", "Org/a", "--json"]
    ) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is False
    assert data["deliveries"][0]["error"] == "simulated delivery failure"


def test_dedupe_cli(tmp_path, capsys) -> None:
    state = tmp_path / "dedupe.json"
    assert cli.main(["dedupe", "evt-1", "--state", str(state), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["new"] is True
    assert data["duplicate"] is False
    assert cli.main(["dedupe", "evt-1", "--state", str(state)]) == 1
    assert "duplicate: evt-1" in capsys.readouterr().out
    assert cli.main(["dedupe", "evt-2", "--state", str(state), "--check-only"]) == 0
    assert "new: evt-2" in capsys.readouterr().out
    assert not json.loads(state.read_text())["seen"].get("evt-2")


def test_publish_dry_run_rejects_schema_mismatch(tmp_path, capsys) -> None:
    manifest = tmp_path / "schema.toml"
    manifest.write_text(
        'org = "Org"\n[[topics]]\nname = "release"\nsubscribers = ["a"]\n'
        'schema = { type = "object", required = ["version"], '
        'properties = { version = { type = "string" } } }\n',
        encoding="utf-8",
    )
    assert cli.main(
        ["publish", "release", "--manifest", str(manifest), "--dry-run", "--payload", "{}"]
    ) == 2
    assert "validation failed" in capsys.readouterr().err
