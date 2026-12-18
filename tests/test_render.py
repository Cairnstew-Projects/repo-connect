from __future__ import annotations

import pytest

from repo_connect import EventError, render_receiver_workflow


def test_render_receiver_workflow() -> None:
    yaml = render_receiver_workflow("repo.released")
    assert "name: \"repo-connect: repo.released\"" in yaml
    assert "  repository_dispatch:" in yaml
    assert '- "repo.released"' in yaml
    assert "runs-on: \"ubuntu-latest\"" in yaml
    assert "github.event.client_payload" in yaml
    assert "${{" in yaml


def test_render_receiver_workflow_custom_name_and_safe_quoting() -> None:
    yaml = render_receiver_workflow(
        "issue:opened", workflow_name="Handle issue", runs_on="self-hosted"
    )
    assert 'name: "Handle issue"' in yaml
    assert '- "issue:opened"' in yaml
    assert 'runs-on: "self-hosted"' in yaml


def test_render_rejects_invalid_topic() -> None:
    with pytest.raises(EventError):
        render_receiver_workflow("bad topic")
