from __future__ import annotations

import json

import pytest

from repo_connect import DedupeError, FileDedupeStore


def test_dedupe_check_and_mark_persists(tmp_path) -> None:
    path = tmp_path / "state" / "dedupe.json"
    now = [100.0]
    store = FileDedupeStore(path, clock=lambda: now[0])
    assert store.check_and_mark("evt-1") is True
    assert store.check_and_mark("evt-1") is False
    assert store.check_and_mark("evt-2") is True
    assert store.seen_ids() == ("evt-1", "evt-2")
    assert json.loads(path.read_text())["seen"].keys() == {"evt-1", "evt-2"}

    reloaded = FileDedupeStore(path, clock=lambda: now[0])
    assert reloaded.is_seen("evt-1")
    assert not reloaded.is_seen("evt-3")
    reloaded.mark("evt-3")
    assert reloaded.is_seen("evt-3")


def test_dedupe_ttl_expires_old_entries(tmp_path) -> None:
    path = tmp_path / "dedupe.json"
    now = [100.0]
    store = FileDedupeStore(path, ttl_seconds=10.0, clock=lambda: now[0])
    assert store.check_and_mark("old") is True
    now[0] = 105.0
    assert store.is_seen("old") is True
    now[0] = 111.0
    assert store.is_seen("old") is False
    assert store.check_and_mark("old") is True


def test_dedupe_validates_state_and_ids(tmp_path) -> None:
    path = tmp_path / "dedupe.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(DedupeError, match="cannot read"):
        FileDedupeStore(path)
    path.write_text(json.dumps({"seen": []}), encoding="utf-8")
    with pytest.raises(DedupeError, match="invalid dedupe state"):
        FileDedupeStore(path)
    store = FileDedupeStore(tmp_path / "ok.json")
    with pytest.raises(DedupeError, match="non-empty"):
        store.is_seen("")
    with pytest.raises(DedupeError, match="ttl_seconds"):
        FileDedupeStore(tmp_path / "x.json", ttl_seconds=-1)
