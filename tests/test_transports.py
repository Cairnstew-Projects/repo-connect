from __future__ import annotations

import io
import json
import urllib.error

import pytest

from repo_connect import DispatchError, RepoRef
from repo_connect import transports as transports_module
from repo_connect.transports import OutboxTransport, RecordingTransport, WebhookTransport


def test_recording_transport_records_and_simulates_failures() -> None:
    transport = RecordingTransport(failing_repos={"Org/b"})
    transport.dispatch(RepoRef("Org", "a"), "release", {"id": "1"})
    with pytest.raises(DispatchError, match="simulated delivery failure"):
        transport.dispatch(RepoRef("Org", "b"), "release", {"id": "1"})
    assert [str(record.repo) for record in transport.deliveries] == ["Org/a", "Org/b"]
    assert transport.deliveries[0].client_payload == {"id": "1"}


def test_webhook_transport_posts_expected_request(monkeypatch) -> None:
    captured = {}

    class FakeResponse:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr(transports_module.urllib.request, "urlopen", fake_urlopen)
    transport = WebhookTransport(
        "https://hooks.example.test/owner/{owner}/repo/{name}",
        token="tok",
        headers={"X-Custom": "yes"},
        timeout=7,
    )
    transport.dispatch(RepoRef("Org", "target"), "release", {"id": "1"})
    request = captured["request"]
    assert request.full_url == "https://hooks.example.test/owner/Org/repo/target"
    assert request.method == "POST"
    assert request.get_header("Authorization") == "Bearer tok"
    assert request.get_header("X-custom") == "yes"
    assert json.loads(request.data) == {
        "repo": "Org/target",
        "event_type": "release",
        "client_payload": {"id": "1"},
    }
    assert captured["timeout"] == 7


def test_webhook_transport_maps_errors(monkeypatch) -> None:
    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 500, "Server Error", {}, io.BytesIO(b"")
        )

    monkeypatch.setattr(transports_module.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(DispatchError, match="webhook returned 500"):
        WebhookTransport("https://example.test").dispatch(
            RepoRef("Org", "target"), "release", {}
        )
    with pytest.raises(DispatchError, match="invalid webhook URL template"):
        WebhookTransport("https://example.test/{missing}").dispatch(
            RepoRef("Org", "target"), "release", {}
        )


def test_outbox_transport_appends_json_lines(tmp_path) -> None:
    outbox_path = tmp_path / "nested" / "outbox.jsonl"
    transport = OutboxTransport(outbox_path)
    transport.dispatch(RepoRef("Org", "a"), "release", {"id": "1"})
    transport.dispatch(RepoRef("Org", "b"), "release", {"id": "2"})
    lines = outbox_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert json.loads(lines[0]) == {
        "repo": "Org/a",
        "event_type": "release",
        "client_payload": {"id": "1"},
    }
    assert json.loads(lines[1])["repo"] == "Org/b"
