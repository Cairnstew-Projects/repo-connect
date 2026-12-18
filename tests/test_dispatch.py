from __future__ import annotations

import io
import json
import urllib.error

import pytest

from repo_connect import (
    DeliveryResult,
    DispatchError,
    Event,
    GitHubTransport,
    ManifestError,
    PublishError,
    RepoRef,
    Topology,
    publish,
)
from repo_connect import dispatch as dispatch_module

MANIFEST = """
org = "Org"

[[topics]]
name = "release"
subscribers = ["a", "b", "c"]
"""


class FakeTransport:
    def __init__(self, failing: set[str] | None = None) -> None:
        self.calls: list[tuple[RepoRef, str, dict]] = []
        self.failing = failing or set()

    def dispatch(self, repo: RepoRef, event_type: str, client_payload) -> None:
        self.calls.append((repo, event_type, dict(client_payload)))
        if repo.name in self.failing:
            raise DispatchError(repo, "boom", status=500)


def test_publish_fans_out_same_envelope() -> None:
    topology = Topology.from_toml(MANIFEST)
    event = Event(
        topic="release",
        data={"v": 1},
        source="Org/a",
        id="e1",
        sent_at="2026-01-01T00:00:00Z",
    )
    transport = FakeTransport()
    result = publish(topology, event, transport=transport)

    assert result.ok
    assert result.event == event
    assert result.failures == ()
    assert result.delivered_to == (
        RepoRef("Org", "a"),
        RepoRef("Org", "b"),
        RepoRef("Org", "c"),
    )
    assert [call[0].name for call in transport.calls] == ["a", "b", "c"]
    assert all(call[1] == "release" for call in transport.calls)
    assert all(call[2] == transport.calls[0][2] for call in transport.calls)
    assert transport.calls[0][2]["id"] == "e1"


def test_publish_attempts_all_and_reports_failures() -> None:
    topology = Topology.from_toml(MANIFEST)
    event = Event(topic="release")
    transport = FakeTransport(failing={"b"})
    result = publish(topology, event, transport=transport)

    assert not result.ok
    assert [d.repo.name for d in result.deliveries] == ["a", "b", "c"]
    assert result.deliveries[1] == DeliveryResult(RepoRef("Org", "b"), status=500, error="boom")
    assert [d.repo.name for d in result.failures] == ["b"]
    with pytest.raises(PublishError, match="1 of 3 deliveries failed"):
        result.raise_for_failures()


def test_publish_isolates_unexpected_transport_errors() -> None:
    class BrokenTransport:
        def dispatch(self, repo, event_type, client_payload) -> None:
            if repo.name == "a":
                raise RuntimeError("unexpected")

    topology = Topology.from_toml(MANIFEST)
    result = publish(topology, Event(topic="release"), transport=BrokenTransport())
    assert not result.ok
    assert "RuntimeError: unexpected" in (result.deliveries[0].error or "")


def test_publish_rejects_unknown_topic() -> None:
    topology = Topology.from_toml(MANIFEST)
    with pytest.raises(ManifestError, match="unknown topic"):
        publish(topology, Event(topic="other"), transport=FakeTransport())


def test_github_transport_request_shape(monkeypatch) -> None:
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

    monkeypatch.setattr(dispatch_module.urllib.request, "urlopen", fake_urlopen)
    transport = GitHubTransport("tok", api_url="https://example.test/api/", timeout=5)
    transport.dispatch(RepoRef("Org", "target"), "release", {"id": "1"})

    request = captured["request"]
    assert request.full_url == "https://example.test/api/repos/Org/target/dispatches"
    assert request.method == "POST"
    assert request.get_header("Authorization") == "Bearer tok"
    assert request.get_header("User-agent") == "repo-connect"
    assert json.loads(request.data) == {
        "event_type": "release",
        "client_payload": {"id": "1"},
    }
    assert captured["timeout"] == 5


def test_github_transport_maps_http_error(monkeypatch) -> None:
    body = io.BytesIO(json.dumps({"message": "Resource not accessible"}).encode())

    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", {}, body)

    monkeypatch.setattr(dispatch_module.urllib.request, "urlopen", fake_urlopen)
    transport = GitHubTransport("tok")
    with pytest.raises(DispatchError) as excinfo:
        transport.dispatch(RepoRef("Org", "target"), "release", {})
    assert excinfo.value.status == 403
    assert "Resource not accessible" in excinfo.value.message


def test_github_transport_maps_url_error(monkeypatch) -> None:
    def fake_urlopen(request, timeout):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(dispatch_module.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(DispatchError, match="request failed: offline"):
        GitHubTransport("tok").dispatch(RepoRef("Org", "target"), "release", {})


def test_transport_requires_token() -> None:
    with pytest.raises(ValueError):
        GitHubTransport("")


def _http_error(url: str, code: int, body: dict | None = None, headers=None):
    payload = io.BytesIO(json.dumps(body or {"message": "error"}).encode())
    return urllib.error.HTTPError(url, code, "error", headers or {}, payload)


def test_github_transport_retries_transient_http_error(monkeypatch) -> None:
    attempts = []
    sleeps = []

    class FakeResponse:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout):
        attempts.append(request.full_url)
        if len(attempts) == 1:
            raise _http_error(request.full_url, 503)
        return FakeResponse()

    monkeypatch.setattr(dispatch_module.urllib.request, "urlopen", fake_urlopen)
    transport = GitHubTransport(
        "tok", retries=1, backoff=0.5, sleep=sleeps.append
    )
    transport.dispatch(RepoRef("Org", "target"), "release", {})
    assert len(attempts) == 2
    assert sleeps == [0.5]


def test_github_transport_respects_retry_after(monkeypatch) -> None:
    attempts = []
    sleeps = []

    class FakeResponse:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout):
        attempts.append(request.full_url)
        if len(attempts) == 1:
            raise _http_error(request.full_url, 429, headers={"Retry-After": "2"})
        return FakeResponse()

    monkeypatch.setattr(dispatch_module.urllib.request, "urlopen", fake_urlopen)
    GitHubTransport("tok", retries=1, sleep=sleeps.append).dispatch(
        RepoRef("Org", "target"), "release", {}
    )
    assert sleeps == [2.0]


def test_github_transport_does_not_retry_403(monkeypatch) -> None:
    attempts = []

    def fake_urlopen(request, timeout):
        attempts.append(request.full_url)
        raise _http_error(request.full_url, 403)

    monkeypatch.setattr(dispatch_module.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(DispatchError) as excinfo:
        GitHubTransport("tok", retries=3, sleep=lambda _: None).dispatch(
            RepoRef("Org", "target"), "release", {}
        )
    assert excinfo.value.status == 403
    assert len(attempts) == 1


def test_publish_concurrency_preserves_order() -> None:
    topology = Topology.from_toml(MANIFEST)
    event = Event(topic="release")
    transport = FakeTransport()
    result = publish(topology, event, transport=transport, max_workers=3)
    assert result.ok
    assert [str(d.repo) for d in result.deliveries] == ["Org/a", "Org/b", "Org/c"]
    assert len(transport.calls) == 3


def test_publish_rejects_invalid_max_workers() -> None:
    topology = Topology.from_toml(MANIFEST)
    with pytest.raises(ValueError, match="max_workers"):
        publish(topology, Event(topic="release"), transport=FakeTransport(), max_workers=0)
