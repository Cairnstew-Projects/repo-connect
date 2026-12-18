"""repo-connect: declarative pub/sub connections between GitHub repositories."""

from __future__ import annotations

from .dispatch import (
    DeliveryResult,
    DispatchError,
    GitHubTransport,
    PublishError,
    PublishResult,
    Transport,
    publish,
)
from .event import (
    MAX_CLIENT_PAYLOAD_BYTES,
    MAX_CLIENT_PAYLOAD_PROPERTIES,
    MAX_EVENT_TYPE_LENGTH,
    Event,
    EventError,
    validate_topic,
)
from .manifest import ManifestError, RepoRef, Topic, Topology
from .render import render_receiver_workflow

__version__ = "0.1.0"

__all__ = [
    "DeliveryResult",
    "DispatchError",
    "Event",
    "EventError",
    "GitHubTransport",
    "MAX_CLIENT_PAYLOAD_BYTES",
    "MAX_CLIENT_PAYLOAD_PROPERTIES",
    "MAX_EVENT_TYPE_LENGTH",
    "ManifestError",
    "PublishError",
    "PublishResult",
    "RepoRef",
    "Topic",
    "Topology",
    "Transport",
    "publish",
    "render_receiver_workflow",
    "validate_topic",
    "__version__",
]
