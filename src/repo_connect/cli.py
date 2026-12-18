"""Command line interface for repo-connect."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import __version__
from .dispatch import GitHubTransport, publish
from .event import Event, EventError
from .manifest import ManifestError, Topology
from .render import render_receiver_workflow

DEFAULT_MANIFEST = "repo-connect.toml"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="repo-connect",
        description="Declarative pub/sub connections between GitHub repositories.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--manifest",
        default=os.environ.get("REPO_CONNECT_MANIFEST", DEFAULT_MANIFEST),
        help=f"path to topology TOML (default: $REPO_CONNECT_MANIFEST or {DEFAULT_MANIFEST})",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_manifest_override(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--manifest",
            default=argparse.SUPPRESS,
            help="path to topology TOML (overrides the global --manifest)",
        )

    validate_parser = subparsers.add_parser("validate", help="validate a topology manifest")
    add_manifest_override(validate_parser)
    validate_parser.set_defaults(func=_cmd_validate)

    topics_parser = subparsers.add_parser("topics", help="list topics and subscribers")
    add_manifest_override(topics_parser)
    topics_parser.set_defaults(func=_cmd_topics)

    render_parser = subparsers.add_parser(
        "render", help="print a receiver workflow for a topic"
    )
    render_parser.add_argument("topic")
    render_parser.add_argument("--name", help="workflow name (default: repo-connect: <topic>)")
    render_parser.add_argument("--runs-on", default="ubuntu-latest", help="runner label")
    add_manifest_override(render_parser)
    render_parser.set_defaults(func=_cmd_render)

    publish_parser = subparsers.add_parser(
        "publish", help="dispatch an event to all subscribers of a topic"
    )
    publish_parser.add_argument("topic")
    publish_parser.add_argument(
        "--payload",
        help="JSON object, @file to read a file, or - for stdin (default: {})",
    )
    publish_parser.add_argument(
        "--source",
        help="source repository recorded in the envelope (default: $GITHUB_REPOSITORY)",
    )
    publish_parser.add_argument(
        "--token",
        help="GitHub token (default: $REPO_CONNECT_TOKEN or $GITHUB_TOKEN)",
    )
    publish_parser.add_argument(
        "--api-url",
        default=os.environ.get("GITHUB_API_URL", "https://api.github.com"),
        help="GitHub REST API base URL (default: $GITHUB_API_URL or https://api.github.com)",
    )
    publish_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the targets and client_payload without calling GitHub",
    )
    add_manifest_override(publish_parser)
    publish_parser.set_defaults(func=_cmd_publish)
    return parser


def _load_topology(args: argparse.Namespace) -> Topology:
    return Topology.load(args.manifest)


def _cmd_validate(args: argparse.Namespace) -> int:
    topology = _load_topology(args)
    subscriber_count = sum(len(topic.subscribers) for topic in topology.topics.values())
    print(
        f"ok: {len(topology.topics)} topic(s), {subscriber_count} subscription(s) "
        f"in org {topology.org}"
    )
    return 0


def _cmd_topics(args: argparse.Namespace) -> int:
    topology = _load_topology(args)
    for name in topology.topic_names:
        subscribers = ", ".join(str(repo) for repo in topology.subscribers_for(name))
        print(f"{name}\t{subscribers}")
    return 0


def _read_payload(raw: str | None) -> dict[str, Any]:
    if raw is None:
        return {}
    if raw == "-":
        text = sys.stdin.read()
    elif raw.startswith("@"):
        path = Path(raw[1:])
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise EventError(f"cannot read payload file {path}: {exc}") from exc
    else:
        text = raw
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise EventError(f"invalid payload JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise EventError("payload must be a JSON object")
    return data


def _cmd_render(args: argparse.Namespace) -> int:
    topology = _load_topology(args)
    topology.subscribers_for(args.topic)  # ensure the topic exists in the manifest
    sys.stdout.write(
        render_receiver_workflow(args.topic, workflow_name=args.name, runs_on=args.runs_on)
    )
    return 0


def _cmd_publish(args: argparse.Namespace) -> int:
    topology = _load_topology(args)
    data = _read_payload(args.payload)
    source = args.source if args.source is not None else os.environ.get("GITHUB_REPOSITORY")
    event = Event(topic=args.topic, data=data, source=source)
    subscribers = topology.subscribers_for(event.topic)
    client_payload = event.to_client_payload()

    if args.dry_run:
        print(
            json.dumps(
                {
                    "event_type": event.topic,
                    "targets": [str(repo) for repo in subscribers],
                    "client_payload": client_payload,
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    token = (
        args.token
        or os.environ.get("REPO_CONNECT_TOKEN")
        or os.environ.get("GITHUB_TOKEN")
    )
    if not token:
        print(
            "error: no GitHub token; set REPO_CONNECT_TOKEN, GITHUB_TOKEN, or pass --token",
            file=sys.stderr,
        )
        return 2
    transport = GitHubTransport(token, api_url=args.api_url)
    result = publish(topology, event, transport=transport)
    if not result.deliveries:
        print(f"no subscribers for topic {event.topic}")
        return 0
    for delivery in result.deliveries:
        if delivery.ok:
            print(f"ok   {delivery.repo}")
        else:
            print(f"fail {delivery.repo}: {delivery.error}", file=sys.stderr)
    return 0 if result.ok else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ManifestError, EventError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
