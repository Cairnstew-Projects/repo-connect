"""Optional JSON Schema validation for event data."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from .event import EventError


class EventSchemaError(EventError):
    """Raised when event data does not match its topic schema."""


def _is_type(value: Any, expected: str) -> bool:
    if expected == "object":
        return isinstance(value, Mapping)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


def _resolve_ref(ref: str, root: Mapping[str, Any]) -> Mapping[str, Any] | None:
    if not ref.startswith("#/"):
        return None
    node: Any = root
    for raw_part in ref[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if not isinstance(node, Mapping) or part not in node:
            return None
        node = node[part]
    return node if isinstance(node, Mapping) else None


def validation_errors(
    schema: Mapping[str, Any],
    data: Any,
    *,
    path: str = "data",
    root: Mapping[str, Any] | None = None,
) -> list[str]:
    """Return JSON Schema (subset) validation errors for ``data``."""
    if not isinstance(schema, Mapping):
        return [f"{path}: schema must be an object"]
    root_schema = schema if root is None else root
    errors: list[str] = []

    if "$ref" in schema:
        ref = schema["$ref"]
        resolved = _resolve_ref(ref, root_schema) if isinstance(ref, str) else None
        if resolved is None:
            return [f"{path}: unresolved $ref {ref!r}"]
        return validation_errors(resolved, data, path=path, root=root_schema)

    for key in ("allOf", "anyOf", "oneOf"):
        subs = schema.get(key)
        if not isinstance(subs, list):
            continue
        matches = [
            sub for sub in subs
            if isinstance(sub, Mapping)
            and not validation_errors(sub, data, path=path, root=root_schema)
        ]
        if key == "allOf":
            for sub in subs:
                if isinstance(sub, Mapping):
                    errors.extend(validation_errors(sub, data, path=path, root=root_schema))
        elif key == "anyOf" and not matches:
            errors.append(f"{path}: does not match anyOf schema")
        elif key == "oneOf" and len(matches) != 1:
            errors.append(f"{path}: must match exactly one oneOf schema")

    if "const" in schema and data != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}")
    if "enum" in schema and data not in schema["enum"]:
        errors.append(f"{path}: value not in enum {schema['enum']!r}")

    expected = schema.get("type")
    if expected is not None:
        types = expected if isinstance(expected, list) else [expected]
        if not any(isinstance(t, str) and _is_type(data, t) for t in types):
            errors.append(f"{path}: expected type {expected!r}, got {type(data).__name__}")
            return errors

    if isinstance(data, Mapping):
        required = schema.get("required")
        if isinstance(required, list):
            for key in required:
                if isinstance(key, str) and key not in data:
                    errors.append(f"{path}: missing required property {key!r}")
        properties = schema.get("properties")
        props = properties if isinstance(properties, Mapping) else {}
        additional = schema.get("additionalProperties", True)
        for key, value in data.items():
            child_path = f"{path}.{key}"
            if key in props and isinstance(props[key], Mapping):
                errors.extend(
                    validation_errors(props[key], value, path=child_path, root=root_schema)
                )
            elif additional is False:
                errors.append(f"{child_path}: additional property not allowed")
            elif isinstance(additional, Mapping):
                errors.extend(
                    validation_errors(additional, value, path=child_path, root=root_schema)
                )

    if isinstance(data, list):
        if isinstance(schema.get("minItems"), int) and len(data) < schema["minItems"]:
            errors.append(f"{path}: expected at least {schema['minItems']} items")
        if isinstance(schema.get("maxItems"), int) and len(data) > schema["maxItems"]:
            errors.append(f"{path}: expected at most {schema['maxItems']} items")
        items = schema.get("items")
        if isinstance(items, Mapping):
            for index, value in enumerate(data):
                errors.extend(
                    validation_errors(items, value, path=f"{path}[{index}]", root=root_schema)
                )

    if isinstance(data, str):
        if isinstance(schema.get("minLength"), int) and len(data) < schema["minLength"]:
            errors.append(f"{path}: shorter than minLength {schema['minLength']}")
        if isinstance(schema.get("maxLength"), int) and len(data) > schema["maxLength"]:
            errors.append(f"{path}: longer than maxLength {schema['maxLength']}")
        pattern = schema.get("pattern")
        if isinstance(pattern, str) and re.search(pattern, data) is None:
            errors.append(f"{path}: does not match pattern {pattern!r}")

    if isinstance(data, (int, float)) and not isinstance(data, bool):
        if isinstance(schema.get("minimum"), (int, float)) and data < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
        if isinstance(schema.get("maximum"), (int, float)) and data > schema["maximum"]:
            errors.append(f"{path}: above maximum {schema['maximum']}")
        if (
            isinstance(schema.get("exclusiveMinimum"), (int, float))
            and data <= schema["exclusiveMinimum"]
        ):
            errors.append(f"{path}: not above exclusiveMinimum {schema['exclusiveMinimum']}")
        if (
            isinstance(schema.get("exclusiveMaximum"), (int, float))
            and data >= schema["exclusiveMaximum"]
        ):
            errors.append(f"{path}: not below exclusiveMaximum {schema['exclusiveMaximum']}")

    return errors


def validate_event_data(schema: Mapping[str, Any] | None, data: Any) -> None:
    """Raise EventSchemaError when data does not match schema."""
    if schema is None:
        return
    errors = validation_errors(schema, data)
    if errors:
        raise EventSchemaError("event data validation failed: " + "; ".join(errors))


def load_schema_file(path: str | Path) -> dict[str, Any]:
    """Load a JSON Schema object from a JSON file."""
    schema_path = Path(path)
    try:
        raw = schema_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise EventSchemaError(f"cannot read schema {schema_path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise EventSchemaError(f"invalid schema JSON {schema_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise EventSchemaError(f"schema {schema_path} must be a JSON object")
    return data
