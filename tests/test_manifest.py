from __future__ import annotations

import pytest

from repo_connect import ManifestError, RepoRef, Topology

MANIFEST = """
org = "Cairnstew-Projects"

[[topics]]
name = "repo.released"
subscribers = ["Cairnstew-Projects.github.io", "docs"]

[[topics]]
name = "upstream.changed"
subscribers = ["tickerkit", "Other-Org/external"]
"""


def test_load_topology_with_org_default_owner() -> None:
    topology = Topology.from_toml(MANIFEST)
    assert topology.org == "Cairnstew-Projects"
    assert topology.topic_names == ("repo.released", "upstream.changed")
    assert topology.subscribers_for("repo.released") == (
        RepoRef("Cairnstew-Projects", "Cairnstew-Projects.github.io"),
        RepoRef("Cairnstew-Projects", "docs"),
    )
    assert topology.subscribers_for("upstream.changed")[1] == RepoRef("Other-Org", "external")


def test_topology_load_file(tmp_path) -> None:
    path = tmp_path / "repo-connect.toml"
    path.write_text(MANIFEST, encoding="utf-8")
    topology = Topology.load(path)
    assert topology.org == "Cairnstew-Projects"


def test_repo_ref_parsing() -> None:
    assert RepoRef.parse("tickerkit", default_owner="Org") == RepoRef("Org", "tickerkit")
    assert RepoRef.parse("Other/repo", default_owner="Org") == RepoRef("Other", "repo")
    for bad in ["", "a/b/c", "/repo", "owner/", "bad repo", "../evil"]:
        with pytest.raises(ManifestError):
            RepoRef.parse(bad, default_owner="Org")


def test_unknown_topic_lists_known_topics() -> None:
    topology = Topology.from_toml(MANIFEST)
    with pytest.raises(ManifestError, match="unknown topic 'nope'"):
        topology.subscribers_for("nope")


def test_duplicate_topic_rejected() -> None:
    text = """
org = "Org"
[[topics]]
name = "x"
subscribers = ["a"]
[[topics]]
name = "x"
subscribers = ["b"]
"""
    with pytest.raises(ManifestError, match="duplicate topic"):
        Topology.from_toml(text)


def test_duplicate_subscriber_rejected() -> None:
    text = """
org = "Org"
[[topics]]
name = "x"
subscribers = ["a", "a"]
"""
    with pytest.raises(ManifestError, match="duplicate subscribers"):
        Topology.from_toml(text)


def test_invalid_manifest_shapes() -> None:
    cases = [
        ("", "requires a non-empty 'org'"),
        ('org = "Org"\nunknown = 1\n', "unknown top-level"),
        ('org = "Org"\ntopics = "x"\n', "array of tables"),
        ('org = "Org"\n[[topics]]\nname = "x"\n', "non-empty 'subscribers'"),
        ('org = "Org"\n[[topics]]\nsubscribers = ["a"]\n', "name must be a string"),
        (
            'org = "Org"\n[[topics]]\nname = "x"\nsubscribers = ["a"]\nextra = true\n',
            "unknown keys",
        ),
    ]
    for text, match in cases:
        with pytest.raises(ManifestError, match=match):
            Topology.from_toml(text)


def test_invalid_toml_and_missing_file(tmp_path) -> None:
    with pytest.raises(ManifestError, match="invalid TOML"):
        Topology.from_toml("org = [")
    with pytest.raises(ManifestError, match="cannot read manifest"):
        Topology.load(tmp_path / "missing.toml")
