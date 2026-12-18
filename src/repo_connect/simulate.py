"""Offline event simulation over a recording transport."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .dispatch import PublishResult, publish
from .doctor import DoctorReport, check_local_workflows
from .event import Event
from .manifest import Topology
from .transports import RecordedDelivery, RecordingTransport


@dataclass(frozen=True)
class SimulationResult:
    event: Event
    result: PublishResult
    recorded: tuple[RecordedDelivery, ...]
    workflows: DoctorReport | None = None

    @property
    def ok(self) -> bool:
        return self.result.ok and (self.workflows is None or self.workflows.ok)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "ok": self.ok,
            "event": {
                "id": self.event.id,
                "topic": self.event.topic,
                "source": self.event.source,
                "sent_at": self.event.sent_at,
                "data": dict(self.event.data),
            },
            "simulated": [
                {
                    "repo": str(record.repo),
                    "event_type": record.event_type,
                    "event_id": record.client_payload.get("id"),
                }
                for record in self.recorded
            ],
            "deliveries": [
                {
                    "repo": str(delivery.repo),
                    "ok": delivery.ok,
                    "status": delivery.status,
                    "error": delivery.error,
                }
                for delivery in self.result.deliveries
            ],
        }
        if self.workflows is not None:
            data["workflows"] = self.workflows.to_dict()
        return data


def simulate(
    topology: Topology,
    topic: str,
    data: Mapping[str, Any] | None = None,
    *,
    source: str | None = None,
    event_id: str | None = None,
    failing_repos: set[str] | None = None,
    workflows_dir: str | Path | None = None,
) -> SimulationResult:
    """Simulate a publish offline using :class:`RecordingTransport`."""
    event_kwargs: dict[str, Any] = {
        "topic": topic,
        "data": dict(data or {}),
        "source": source,
    }
    if event_id is not None:
        event_kwargs["id"] = event_id
    event = Event(**event_kwargs)
    transport = RecordingTransport(failing_repos=failing_repos)
    result = publish(topology, event, transport=transport)
    workflow_report = (
        check_local_workflows(topology, workflows_dir) if workflows_dir else None
    )
    return SimulationResult(
        event=event,
        result=result,
        recorded=tuple(transport.deliveries),
        workflows=workflow_report,
    )
