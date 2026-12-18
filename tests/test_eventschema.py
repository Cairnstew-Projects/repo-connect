from __future__ import annotations

import json

import pytest

from repo_connect import Event, EventError, EventSchemaError, Topology, publish
from repo_connect.eventschema import (
    load_schema_file,
    validate_event_data,
    validation_errors,
)

SCHEMA = {
    "type": "object",
    "required": ["version"],
    "additionalProperties": False,
    "properties": {
        "version": {"type": "string", "pattern": r"^\d+\.\d+\.\d+$"},
        "count": {"type": "integer", "minimum": 1},
        "tags": {"type": "array", "items": {"type": "string"}, "minItems": 1},
        "mode": {"enum": ["fast", "safe"]},
    },
}


def test_validation_errors_accepts_valid_data() -> None:
    data = {"version": "1.2.3", "count": 2, "tags": ["a"], "mode": "safe"}
    assert validation_errors(SCHEMA, data) == []


def test_validation_errors_reports_nested_problems() -> None:
    errors = validation_errors(
        SCHEMA, {"count": 0, "tags": [], "mode": "slow", "extra": True}
    )
    text = "\n".join(errors)
    assert "missing required property 'version'" in text
    assert "data.count: below minimum 1" in text
    assert "data.tags: expected at least 1 items" in text
    assert "data.mode: value not in enum" in text
    assert "data.extra: additional property not allowed" in text


def test_validation_errors_supports_refs_and_combinators() -> None:
    schema = {
        "$defs": {"version": {"type": "string", "minLength": 3}},
        "type": "object",
        "properties": {
            "v": {"$ref": "#/$defs/version"},
            "w": {"anyOf": [{"type": "string"}, {"type": "integer"}]},
            "x": {"oneOf": [{"const": 1}, {"const": 2}]},
            "y": {"allOf": [{"type": "string"}, {"maxLength": 2}]},
        },
    }
    assert validation_errors(schema, {"v": "abc", "w": 1, "x": 2, "y": "ab"}) == []
    errors = validation_errors(schema, {"v": "a", "w": True, "x": 3, "y": "abc"})
    text = "\n".join(errors)
    assert "minLength 3" in text
    assert "does not match anyOf" in text
    assert "must match exactly one oneOf" in text
    assert "longer than maxLength 2" in text


def test_validate_event_data_raises_event_schema_error() -> None:
    validate_event_data(SCHEMA, {"version": "1.0.0"})
    validate_event_data(None, {"anything": True})
    with pytest.raises(EventSchemaError, match="validation failed"):
        validate_event_data(SCHEMA, {"version": "bad"})
    with pytest.raises(EventError):
        validate_event_data(SCHEMA, {})


def test_load_schema_file(tmp_path) -> None:
    path = tmp_path / "schema.json"
    path.write_text(json.dumps(SCHEMA), encoding="utf-8")
    assert load_schema_file(path) == SCHEMA
    with pytest.raises(EventSchemaError, match="cannot read"):
        load_schema_file(tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("[1,2]", encoding="utf-8")
    with pytest.raises(EventSchemaError, match="JSON object"):
        load_schema_file(bad)
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(EventSchemaError, match="invalid schema JSON"):
        load_schema_file(bad)


def test_manifest_inline_schema_and_publish_validation() -> None:
    manifest = '''
org = "Org"

[[topics]]
name = "release"
subscribers = ["a"]
schema = { type = "object", required = ["version"], properties = { version = { type = "string" } } }
'''
    topology = Topology.from_toml(manifest)
    topic = topology.topics["release"]
    assert topic.schema is not None
    assert topic.schema["required"] == ["version"]

    class FakeTransport:
        def __init__(self) -> None:
            self.calls = []

        def dispatch(self, repo, event_type, client_payload) -> None:
            self.calls.append((repo, event_type, client_payload))

    transport = FakeTransport()
    result = publish(
        topology, Event(topic="release", data={"version": "1.0.0"}), transport=transport
    )
    assert result.ok
    assert len(transport.calls) == 1
    with pytest.raises(EventSchemaError, match="missing required property 'version'"):
        publish(topology, Event(topic="release", data={}), transport=transport)


def test_manifest_rejects_invalid_schema_shape() -> None:
    from repo_connect import ManifestError

    with pytest.raises(ManifestError, match="schema must be"):
        Topology.from_toml(
            'org = "Org"\n[[topics]]\nname = "x"\nsubscribers = ["a"]\nschema = "not-a-table"\n'
        )
