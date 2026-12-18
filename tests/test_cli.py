from __future__ import annotations

import json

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
        def __init__(self, token: str, *, api_url: str = "") -> None:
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
        def __init__(self, token: str, *, api_url: str = "") -> None:
            pass

        def dispatch(self, repo, event_type, client_payload) -> None:
            seen.append(str(repo))

    monkeypatch.setattr(cli, "GitHubTransport", FakeTransport)
    assert cli.main(["publish", "release", "--manifest", str(path), "--token", "tok"]) == 0
    assert seen == ["Org/a", "Org/b"]
    assert "ok   Org/a" in capsys.readouterr().out
