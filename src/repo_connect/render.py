"""Render minimal GitHub Actions receiver workflows for repo-connect topics."""

from __future__ import annotations

import json
import re

from .event import validate_topic

_TEMPLATE = """\
# Minimal repo-connect receiver workflow for topic @@TOPIC@@.
# Generated with `repo-connect render @@TOPIC@@`; edit freely.
name: @@NAME@@
run-name: @@RUN_NAME@@
on:
  repository_dispatch:
    types:
      - @@TOPIC_JSON@@
permissions:
  contents: read
jobs:
  handle:
    runs-on: @@RUNS_ON@@
    steps:
      - name: Log repo-connect event
        env:
          REPO_CONNECT_TOPIC: ${{ github.event.action }}
          REPO_CONNECT_PAYLOAD: ${{ toJSON(github.event.client_payload) }}
        run: |
          echo "repo-connect topic: $REPO_CONNECT_TOPIC"
          printf '%s\\n' "$REPO_CONNECT_PAYLOAD"
        # Add your handling steps below.
"""


def workflow_filename(topic: str) -> str:
    """Return the deterministic receiver workflow filename for ``topic``."""
    validate_topic(topic)
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", topic).strip("-") or "topic"
    return f"on-{slug}.yml"


def render_receiver_workflow(
    topic: str,
    *,
    workflow_name: str | None = None,
    runs_on: str = "ubuntu-latest",
) -> str:
    """Return a small subscriber workflow triggering on ``topic``."""
    validate_topic(topic)
    name = workflow_name or f"repo-connect: {topic}"
    run_name = topic + " ${{ github.event.client_payload.id }}"
    return (
        _TEMPLATE.replace("@@TOPIC@@", topic)
        .replace("@@NAME@@", json.dumps(name))
        .replace("@@RUN_NAME@@", json.dumps(run_name))
        .replace("@@TOPIC_JSON@@", json.dumps(topic))
        .replace("@@RUNS_ON@@", json.dumps(runs_on))
    )
