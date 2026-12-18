"""Static JSON Schema for repo-connect manifest files."""

from __future__ import annotations

from typing import Any


def manifest_schema() -> dict[str, Any]:
    """Return a JSON Schema describing repo-connect.toml structure."""
    topic_pattern = r"^[A-Za-z0-9](?:[A-Za-z0-9._:/-]*[A-Za-z0-9])?$"
    repo_pattern = r"^(?:[A-Za-z0-9][A-Za-z0-9._-]*/)?[A-Za-z0-9._-]+$"
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": (
            "https://raw.githubusercontent.com/Cairnstew-Projects/"
            "repo-connect/main/schema/repo-connect.schema.json"
        ),
        "title": "repo-connect topology manifest",
        "type": "object",
        "additionalProperties": False,
        "required": ["org"],
        "properties": {
            "org": {
                "type": "string",
                "pattern": r"^[A-Za-z0-9][A-Za-z0-9._-]*$",
            },
            "topics": {
                "type": "array",
                "items": {"$ref": "#/$defs/topic"},
            },
        },
        "$defs": {
            "topic": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "subscribers"],
                "properties": {
                    "name": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": 100,
                        "pattern": topic_pattern,
                    },
                    "subscribers": {
                        "type": "array",
                        "minItems": 1,
                        "uniqueItems": True,
                        "items": {"type": "string", "pattern": repo_pattern},
                    },
                    "schema": {
                        "type": "object",
                        "description": "Optional inline JSON Schema for Event.data",
                    },
                },
            }
        },
    }


INIT_MANIFEST_TEMPLATE = """\
# repo-connect topology manifest.
# Short subscriber names resolve under `org`; use `owner/repo` for other owners.
org = "your-org"

[[topics]]
name = "repo.released"
subscribers = ["subscriber-repo"]
"""
