from __future__ import annotations

import json

from repo_connect import Topology, simulate

MANIFEST = """
org = "Org"

[[topics]]
name = "release"
subscribers = ["a", "b"]
"""


def test_simulate_offline_records_deliveries() -> None:
    topology = Topology.from_toml(MANIFEST)
    result = simulate(
        topology,
        "release",
        {"version": "1.0.0"},
        source="Org/publisher",
        event_id="evt-sim",
    )
    assert result.ok
    assert result.event.id == "evt-sim"
    assert [str(record.repo) for record in result.recorded] == ["Org/a", "Org/b"]
    data = result.to_dict()
    assert data["ok"] is True
    assert data["event"]["id"] == "evt-sim"
    assert [d["repo"] for d in data["simulated"]] == ["Org/a", "Org/b"]
    assert all(d["ok"] for d in data["deliveries"])
    json.dumps(data)


def test_simulate_failure_and_workflows(tmp_path) -> None:
    topology = Topology.from_toml(MANIFEST)
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "on-release.yml").write_text(
        "on:\n  repository_dispatch:\n    types: [release]\n", encoding="utf-8"
    )
    ok = simulate(topology, "release", workflows_dir=workflows)
    assert ok.ok
    assert ok.workflows is not None and ok.workflows.ok
    assert ok.to_dict()["workflows"]["ok"] is True

    failed = simulate(topology, "release", failing_repos={"Org/b"})
    assert not failed.ok
    assert [d.ok for d in failed.result.deliveries] == [True, False]
    assert failed.result.deliveries[1].error == "simulated delivery failure"
