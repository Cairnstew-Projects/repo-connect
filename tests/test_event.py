from __future__ import annotations

import json

import pytest

from repo_connect import Event, EventError, validate_topic


def test_validate_topic_accepts_reasonable_names() -> None:
    for topic in ["release", "repo.released", "issue:opened", "a_b-c/d"]:
        assert validate_topic(topic) == topic


@pytest.mark.parametrize(
    "topic",
    ["", " has space", "bad space", "trailing/", "x" * 101, ".leading"],
)
def test_validate_topic_rejects_bad_names(topic: str) -> None:
    with pytest.raises(EventError):
        validate_topic(topic)


def test_event_roundtrip() -> None:
    event = Event(
        topic="repo.released",
        data={"version": "1.2.3"},
        source="Cairnstew-Projects/tickerkit",
        id="evt-1",
        sent_at="2026-01-01T00:00:00Z",
    )
    payload = event.to_client_payload()
    assert payload == {
        "id": "evt-1",
        "topic": "repo.released",
        "source": "Cairnstew-Projects/tickerkit",
        "sent_at": "2026-01-01T00:00:00Z",
        "data": {"version": "1.2.3"},
    }
    parsed = Event.from_client_payload(payload, action="repo.released")
    assert parsed == event


def test_event_envelope_has_room_for_data() -> None:
    payload = Event(topic="release", data={"x": 1}).to_client_payload()
    assert len(payload) == 5
    assert payload["source"] is None


def test_event_rejects_oversized_payload() -> None:
    event = Event(topic="release", data={"blob": "x" * (64 * 1024)})
    with pytest.raises(EventError, match="64 KB"):
        event.to_client_payload()


def test_event_measures_utf8_bytes() -> None:
    event = Event(topic="release", data={"blob": "\u00e9" * (33 * 1024)})
    with pytest.raises(EventError, match="64 KB"):
        event.to_client_payload()


def test_event_rejects_non_json_data() -> None:
    event = Event(topic="release", data={"bad": {1, 2}})
    with pytest.raises(EventError, match="JSON-serialisable"):
        event.to_client_payload()


def test_event_rejects_non_mapping_data() -> None:
    with pytest.raises(EventError, match="JSON object"):
        Event(topic="release", data=["not", "a", "dict"])  # type: ignore[arg-type]


def test_from_client_payload_checks_action_and_fields() -> None:
    payload = {
        "id": "evt-1",
        "topic": "release",
        "source": None,
        "sent_at": "2026-01-01T00:00:00Z",
        "data": {},
    }
    with pytest.raises(EventError, match="does not match"):
        Event.from_client_payload(payload, action="other")
    with pytest.raises(EventError, match="id"):
        Event.from_client_payload({**payload, "id": ""})
    with pytest.raises(EventError, match="data"):
        Event.from_client_payload({**payload, "data": []})
    # Missing topic falls back to github.event.action.
    without_topic = {k: v for k, v in payload.items() if k != "topic"}
    assert Event.from_client_payload(without_topic, action="release").topic == "release"


def test_default_id_and_sent_at_are_populated() -> None:
    event = Event(topic="release")
    assert event.id
    assert event.sent_at.endswith("Z")
    json.dumps(event.to_client_payload())
