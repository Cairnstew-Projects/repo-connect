"""Event envelope and GitHub repository_dispatch limits."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

MAX_EVENT_TYPE_LENGTH = 100
MAX_CLIENT_PAYLOAD_BYTES = 64 * 1024 - 1
MAX_CLIENT_PAYLOAD_PROPERTIES = 10

_EVENT_TYPE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._:/-]*[A-Za-z0-9])?$")


class EventError(ValueError):
    """Raised when an event or payload is not valid for repository_dispatch."""


def validate_topic(topic: str) -> str:
    """Validate a topic (GitHub ``event_type``) and return it unchanged."""
    if not isinstance(topic, str) or not topic:
        raise EventError("topic must be a non-empty string")
    if len(topic) > MAX_EVENT_TYPE_LENGTH:
        raise EventError(
            f"topic {topic!r} is too long: {len(topic)} > {MAX_EVENT_TYPE_LENGTH} characters"
        )
    if not _EVENT_TYPE_RE.match(topic):
        raise EventError(
            f"topic {topic!r} must start and end with an alphanumeric character and contain "
            "only alphanumerics, '.', '_', ':', '-', or '/'"
        )
    return topic


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class Event:
    """A repo-connect event, serialised into ``client_payload``.

    The envelope has five top-level properties (``id``, ``topic``, ``source``,
    ``sent_at``, ``data``), safely under GitHub's limit of ten. Putting the
    caller's payload under ``data`` keeps arbitrary JSON within that limit.
    """

    topic: str
    data: Mapping[str, Any] = field(default_factory=dict)
    source: str | None = None
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    sent_at: str = field(default_factory=_utc_now)

    def __post_init__(self) -> None:
        validate_topic(self.topic)
        if not isinstance(self.id, str) or not self.id:
            raise EventError("event id must be a non-empty string")
        if self.source is not None and not isinstance(self.source, str):
            raise EventError("event source must be a string or None")
        if not isinstance(self.sent_at, str) or not self.sent_at:
            raise EventError("event sent_at must be a non-empty string")
        if not isinstance(self.data, Mapping):
            raise EventError("event data must be a JSON object")

    def to_client_payload(self) -> dict[str, Any]:
        """Return the validated ``client_payload`` object sent to GitHub."""
        payload: dict[str, Any] = {
            "id": self.id,
            "topic": self.topic,
            "source": self.source,
            "sent_at": self.sent_at,
            "data": dict(self.data),
        }
        if len(payload) > MAX_CLIENT_PAYLOAD_PROPERTIES:
            raise EventError(
                f"client_payload has {len(payload)} top-level properties; "
                f"GitHub allows at most {MAX_CLIENT_PAYLOAD_PROPERTIES}"
            )
        try:
            encoded = json.dumps(
                payload, separators=(",", ":"), ensure_ascii=False
            ).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise EventError(f"event data is not JSON-serialisable: {exc}") from exc
        if len(encoded) > MAX_CLIENT_PAYLOAD_BYTES:
            raise EventError(
                f"client_payload is {len(encoded)} bytes; GitHub requires fewer than 64 KB"
            )
        return payload

    @classmethod
    def from_client_payload(
        cls, payload: Mapping[str, Any], *, action: str | None = None
    ) -> Event:
        """Parse a received ``github.event.client_payload`` back into an Event.

        If ``action`` (``github.event.action`` in Actions) is supplied, it must
        match the envelope's topic.
        """
        if not isinstance(payload, Mapping):
            raise EventError("client_payload must be a JSON object")
        topic = payload.get("topic")
        if topic is None and action is not None:
            topic = action
        if not isinstance(topic, str):
            raise EventError("client_payload.topic must be a string")
        validate_topic(topic)
        if action is not None and action != topic:
            raise EventError(f"event action {action!r} does not match payload topic {topic!r}")
        event_id = payload.get("id")
        if not isinstance(event_id, str) or not event_id:
            raise EventError("client_payload.id must be a non-empty string")
        source = payload.get("source")
        if source is not None and not isinstance(source, str):
            raise EventError("client_payload.source must be a string or null")
        sent_at = payload.get("sent_at")
        if not isinstance(sent_at, str) or not sent_at:
            raise EventError("client_payload.sent_at must be a non-empty string")
        data = payload.get("data", {})
        if not isinstance(data, Mapping):
            raise EventError("client_payload.data must be a JSON object")
        return cls(
            topic=topic,
            data=dict(data),
            source=source,
            id=event_id,
            sent_at=sent_at,
        )
