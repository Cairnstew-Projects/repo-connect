"""repo-connect: declarative pub/sub connections between GitHub repositories."""

from __future__ import annotations

from .auth import (
    AuthError,
    GitHubAppTokenProvider,
    StaticTokenProvider,
    TokenProvider,
    load_private_key,
    make_app_jwt,
)
from .dispatch import (
    DeliveryResult,
    DispatchError,
    GitHubTransport,
    PublishError,
    PublishResult,
    Transport,
    publish,
)
from .doctor import Check, DoctorReport, GitHubReadError, check_local_workflows, run_doctor
from .event import (
    MAX_CLIENT_PAYLOAD_BYTES,
    MAX_CLIENT_PAYLOAD_PROPERTIES,
    MAX_EVENT_TYPE_LENGTH,
    Event,
    EventError,
    validate_topic,
)
from .manifest import ManifestError, RepoRef, Topic, Topology
from .render import render_receiver_workflow, workflow_filename
from .verify import RunCheck, VerificationError, verify_event, wait_for_run

__version__ = "0.1.0"

__all__ = [
    "AuthError",
    "DeliveryResult",
    "DispatchError",
    "Event",
    "EventError",
    "GitHubAppTokenProvider",
    "GitHubReadError",
    "GitHubTransport",
    "StaticTokenProvider",
    "TokenProvider",
    "load_private_key",
    "make_app_jwt",
    "Check",
    "DoctorReport",
    "MAX_CLIENT_PAYLOAD_BYTES",
    "MAX_CLIENT_PAYLOAD_PROPERTIES",
    "MAX_EVENT_TYPE_LENGTH",
    "ManifestError",
    "PublishError",
    "PublishResult",
    "RepoRef",
    "RunCheck",
    "Topic",
    "Topology",
    "Transport",
    "VerificationError",
    "publish",
    "render_receiver_workflow",
    "run_doctor",
    "check_local_workflows",
    "validate_topic",
    "verify_event",
    "wait_for_run",
    "workflow_filename",
    "__version__",
]
