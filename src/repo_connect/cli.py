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
from .auth import DEFAULT_API_URL as DEFAULT_AUTH_API_URL
from .auth import AuthError, GitHubAppTokenProvider
from .dedupe import DedupeError, FileDedupeStore
from .dispatch import GitHubTransport, publish
from .doctor import DEFAULT_API_URL as DEFAULT_DOCTOR_API_URL
from .doctor import check_local_workflows, run_doctor
from .event import Event, EventError
from .eventschema import validate_event_data
from .manifest import ManifestError, Topology
from .render import render_receiver_workflow, workflow_filename
from .schema import INIT_MANIFEST_TEMPLATE, manifest_schema
from .simulate import simulate
from .verify import RunCheck, VerificationError, verify_event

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
    parser.add_argument(
        "--manifest-repo",
        default=os.environ.get("REPO_CONNECT_MANIFEST_REPO"),
        help="load manifest from GitHub repo owner/name instead of local path",
    )
    parser.add_argument(
        "--manifest-ref",
        default=os.environ.get("REPO_CONNECT_MANIFEST_REF", "main"),
        help="git ref for --manifest-repo (default: main)",
    )
    parser.add_argument(
        "--manifest-path",
        default=os.environ.get("REPO_CONNECT_MANIFEST_PATH", "repo-connect.toml"),
        help="file path inside --manifest-repo (default: repo-connect.toml)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit machine-readable JSON to stdout where supported",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_common_overrides(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--manifest",
            default=argparse.SUPPRESS,
            help="path to topology TOML (overrides the global --manifest)",
        )
        sub.add_argument(
            "--manifest-repo",
            default=argparse.SUPPRESS,
            help="load manifest from GitHub repo owner/name",
        )
        sub.add_argument(
            "--manifest-ref",
            default=argparse.SUPPRESS,
            help="git ref for --manifest-repo",
        )
        sub.add_argument(
            "--manifest-path",
            default=argparse.SUPPRESS,
            help="file path inside --manifest-repo",
        )
        sub.add_argument(
            "--json",
            action="store_true",
            default=argparse.SUPPRESS,
            help="emit machine-readable JSON to stdout where supported",
        )

    def add_auth_options(sub: argparse.ArgumentParser) -> None:
        sub.add_argument(
            "--app-id",
            help="GitHub App id for token minting (default: $REPO_CONNECT_APP_ID)",
        )
        sub.add_argument(
            "--app-private-key",
            help="GitHub App private key PEM path or text (default: $REPO_CONNECT_APP_PRIVATE_KEY)",
        )
        sub.add_argument(
            "--installation-id",
            help=(
                "GitHub App installation id (default: $REPO_CONNECT_INSTALLATION_ID; "
                "otherwise resolved from manifest org)"
            ),
        )

    validate_parser = subparsers.add_parser("validate", help="validate a topology manifest")
    add_common_overrides(validate_parser)
    validate_parser.set_defaults(func=_cmd_validate)

    topics_parser = subparsers.add_parser("topics", help="list topics and subscribers")
    add_common_overrides(topics_parser)
    topics_parser.set_defaults(func=_cmd_topics)

    render_parser = subparsers.add_parser(
        "render", help="print or write receiver workflows for manifest topics"
    )
    render_parser.add_argument("topic", nargs="?", help="topic to render (omit with --all)")
    render_parser.add_argument(
        "--all", action="store_true", help="render workflows for every topic in the manifest"
    )
    render_parser.add_argument(
        "--output-dir", help="write rendered workflow files into this directory"
    )
    render_parser.add_argument("--name", help="workflow name (default: repo-connect: <topic>)")
    render_parser.add_argument("--runs-on", default="ubuntu-latest", help="runner label")
    add_common_overrides(render_parser)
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
        "--event-id",
        help="explicit event id (default: generated UUID4)",
    )
    publish_parser.add_argument(
        "--retries",
        type=int,
        default=2,
        help="retries for transient GitHub API errors (default: 2)",
    )
    publish_parser.add_argument(
        "--max-workers",
        type=int,
        default=1,
        help="bounded fan-out concurrency (default: 1 = sequential)",
    )
    publish_parser.add_argument(
        "--report",
        help="write a JSON publish receipt to this path",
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
    publish_parser.add_argument(
        "--wait",
        action="store_true",
        help="after dispatch, wait for subscriber workflow runs matching the event id",
    )
    publish_parser.add_argument(
        "--wait-timeout",
        type=float,
        default=180.0,
        help="seconds to wait per subscriber when --wait is set (default: 180)",
    )
    add_auth_options(publish_parser)
    add_common_overrides(publish_parser)
    publish_parser.set_defaults(func=_cmd_publish)

    doctor_parser = subparsers.add_parser(
        "doctor", help="check manifest, rendering, and optionally GitHub wiring"
    )
    doctor_parser.add_argument(
        "--live",
        action="store_true",
        help="also check repository access and receiver workflows via GitHub API",
    )
    doctor_parser.add_argument(
        "--token",
        help="GitHub token for --live (default: $REPO_CONNECT_TOKEN or $GITHUB_TOKEN)",
    )
    doctor_parser.add_argument(
        "--api-url",
        default=os.environ.get("GITHUB_API_URL", DEFAULT_DOCTOR_API_URL),
        help="GitHub REST API base URL (default: $GITHUB_API_URL or https://api.github.com)",
    )
    add_auth_options(doctor_parser)
    add_common_overrides(doctor_parser)
    doctor_parser.set_defaults(func=_cmd_doctor)

    verify_parser = subparsers.add_parser(
        "verify", help="wait for subscriber workflow runs matching an event id"
    )
    verify_parser.add_argument("topic")
    verify_parser.add_argument("--event-id", required=True, help="event id to look for")
    verify_parser.add_argument(
        "--token", help="GitHub token (default: $REPO_CONNECT_TOKEN or $GITHUB_TOKEN)"
    )
    verify_parser.add_argument(
        "--api-url",
        default=os.environ.get("GITHUB_API_URL", "https://api.github.com"),
        help="GitHub REST API base URL (default: $GITHUB_API_URL or https://api.github.com)",
    )
    verify_parser.add_argument(
        "--timeout", type=float, default=180.0, help="seconds to wait per subscriber"
    )
    verify_parser.add_argument(
        "--interval", type=float, default=3.0, help="seconds between polls"
    )
    add_auth_options(verify_parser)
    add_common_overrides(verify_parser)
    verify_parser.set_defaults(func=_cmd_verify)

    init_parser = subparsers.add_parser("init", help="write a starter topology manifest")
    init_parser.add_argument("--force", action="store_true", help="overwrite an existing manifest")
    add_common_overrides(init_parser)
    init_parser.set_defaults(func=_cmd_init)

    schema_parser = subparsers.add_parser("schema", help="print the manifest JSON Schema")
    schema_parser.add_argument("--output", help="write schema JSON to this path")
    schema_parser.set_defaults(func=_cmd_schema)

    route_parser = subparsers.add_parser("route", help="show subscribers for a topic")
    route_parser.add_argument("topic")
    add_common_overrides(route_parser)
    route_parser.set_defaults(func=_cmd_route)

    check_parser = subparsers.add_parser(
        "check-workflows", help="check local workflow files listen for manifest topics"
    )
    check_parser.add_argument(
        "--dir",
        default=".github/workflows",
        help="directory containing workflow YAML files (default: .github/workflows)",
    )
    add_common_overrides(check_parser)
    check_parser.set_defaults(func=_cmd_check_workflows)

    simulate_parser = subparsers.add_parser(
        "simulate", help="simulate publishing offline with a recording transport"
    )
    simulate_parser.add_argument("topic")
    simulate_parser.add_argument(
        "--payload",
        help="JSON object, @file to read a file, or - for stdin (default: {})",
    )
    simulate_parser.add_argument(
        "--source",
        help="source repository recorded in the envelope (default: $GITHUB_REPOSITORY)",
    )
    simulate_parser.add_argument("--event-id", help="explicit event id")
    simulate_parser.add_argument(
        "--fail-repo",
        action="append",
        default=[],
        metavar="REPO",
        help="simulate delivery failure for repo (repeatable)",
    )
    simulate_parser.add_argument(
        "--workflows",
        metavar="DIR",
        help="also run local workflow drift check against DIR",
    )
    add_common_overrides(simulate_parser)
    simulate_parser.set_defaults(func=_cmd_simulate)

    dedupe_parser = subparsers.add_parser(
        "dedupe", help="check/record an event id in a file-backed dedupe store"
    )
    dedupe_parser.add_argument("event_id")
    dedupe_parser.add_argument(
        "--state",
        default="repo-connect-dedupe.json",
        help="dedupe state JSON path (default: repo-connect-dedupe.json)",
    )
    dedupe_parser.add_argument(
        "--ttl-seconds", type=float, help="expire recorded ids older than this"
    )
    dedupe_parser.add_argument(
        "--check-only", action="store_true", help="report without marking"
    )
    add_common_overrides(dedupe_parser)
    dedupe_parser.set_defaults(func=_cmd_dedupe)
    return parser


def _load_topology(args: argparse.Namespace) -> Topology:
    manifest_repo = getattr(args, "manifest_repo", None)
    if manifest_repo:
        return Topology.from_github(
            manifest_repo,
            path=getattr(args, "manifest_path", "repo-connect.toml"),
            ref=getattr(args, "manifest_ref", "main"),
            token=_static_token(args),
            api_url=getattr(
                args, "api_url", os.environ.get("GITHUB_API_URL", "https://api.github.com")
            ),
        )
    return Topology.load(args.manifest)


def _topic_entries(topology: Topology) -> list[dict[str, Any]]:
    return [
        {
            "name": name,
            "subscribers": [str(repo) for repo in topology.subscribers_for(name)],
        }
        for name in topology.topic_names
    ]


def _subscription_count(topology: Topology) -> int:
    return sum(len(topic.subscribers) for topic in topology.topics.values())


def _static_token(args: argparse.Namespace) -> str | None:
    return (
        getattr(args, "token", None)
        or os.environ.get("REPO_CONNECT_TOKEN")
        or os.environ.get("GITHUB_TOKEN")
    )


def _resolve_token(args: argparse.Namespace, topology: Topology) -> str | None:
    token = _static_token(args)
    if token:
        return token
    app_id = getattr(args, "app_id", None) or os.environ.get("REPO_CONNECT_APP_ID")
    private_key = getattr(args, "app_private_key", None) or os.environ.get(
        "REPO_CONNECT_APP_PRIVATE_KEY"
    )
    if not (app_id and private_key):
        return None
    installation_id = getattr(args, "installation_id", None) or os.environ.get(
        "REPO_CONNECT_INSTALLATION_ID"
    )
    provider = GitHubAppTokenProvider(
        app_id,
        private_key,
        installation_id=installation_id,
        owner=topology.org,
        api_url=getattr(
            args, "api_url", os.environ.get("GITHUB_API_URL", DEFAULT_AUTH_API_URL)
        ),
    )
    return provider.token()


def _cmd_validate(args: argparse.Namespace) -> int:
    topology = _load_topology(args)
    if args.json:
        print(
            json.dumps(
                {
                    "ok": True,
                    "org": topology.org,
                    "topics": _topic_entries(topology),
                    "subscription_count": _subscription_count(topology),
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0
    print(
        f"ok: {len(topology.topics)} topic(s), {_subscription_count(topology)} subscription(s) "
        f"in org {topology.org}"
    )
    return 0


def _cmd_topics(args: argparse.Namespace) -> int:
    topology = _load_topology(args)
    if args.json:
        print(
            json.dumps(
                {"org": topology.org, "topics": _topic_entries(topology)},
                indent=2,
                sort_keys=True,
            )
        )
        return 0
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
    if args.all and args.topic:
        raise EventError("render accepts either TOPIC or --all, not both")
    if not args.all and not args.topic:
        raise EventError("render requires TOPIC or --all")
    if args.all and args.name:
        raise EventError("--name cannot be combined with --all")

    topics = list(topology.topic_names) if args.all else [args.topic]
    for topic in topics:
        topology.subscribers_for(topic)  # ensure the topic exists in the manifest

    entries: list[dict[str, str]] = []
    output_dir = Path(args.output_dir) if args.output_dir else None
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=True)
    for topic in topics:
        workflow = render_receiver_workflow(
            topic,
            workflow_name=args.name if len(topics) == 1 else None,
            runs_on=args.runs_on,
        )
        filename = workflow_filename(topic)
        if output_dir is not None:
            path = output_dir / filename
            path.write_text(workflow, encoding="utf-8")
            entries.append({"topic": topic, "path": str(path), "workflow": workflow})
        else:
            entries.append({"topic": topic, "path": filename, "workflow": workflow})

    if args.json:
        print(json.dumps({"workflows": entries}, indent=2, sort_keys=True))
    elif output_dir is not None:
        for entry in entries:
            print(entry["path"])
    elif len(entries) == 1:
        sys.stdout.write(entries[0]["workflow"])
    else:
        for entry in entries:
            sys.stdout.write(f"# ===== {entry['topic']} =====\n{entry['workflow']}\n")
    return 0


def _cmd_publish(args: argparse.Namespace) -> int:
    topology = _load_topology(args)
    data = _read_payload(args.payload)
    source = args.source if args.source is not None else os.environ.get("GITHUB_REPOSITORY")
    event_kwargs: dict[str, Any] = {"topic": args.topic, "data": data, "source": source}
    if args.event_id is not None:
        event_kwargs["id"] = args.event_id
    event = Event(**event_kwargs)
    subscribers = topology.subscribers_for(event.topic)
    topic_def = topology.topics[event.topic]
    validate_event_data(topic_def.schema, event.data)
    client_payload = event.to_client_payload()

    if args.dry_run:
        print(
            json.dumps(
                {
                    "event_id": event.id,
                    "event_type": event.topic,
                    "targets": [str(repo) for repo in subscribers],
                    "client_payload": client_payload,
                },
                indent=2,
                sort_keys=True,
            )
        )
        return 0

    token = _resolve_token(args, topology)
    if not token:
        print(
            "error: no GitHub token; set REPO_CONNECT_TOKEN, GITHUB_TOKEN, pass --token, "
            "or configure REPO_CONNECT_APP_ID/REPO_CONNECT_APP_PRIVATE_KEY",
            file=sys.stderr,
        )
        return 2
    transport = GitHubTransport(token, api_url=args.api_url, retries=args.retries)
    result = publish(
        topology, event, transport=transport, max_workers=args.max_workers
    )

    verification: tuple[RunCheck, ...] | None = None
    if args.wait and result.ok and result.deliveries:
        verification = verify_event(
            topology,
            event.topic,
            event.id,
            token=token,
            api_url=args.api_url,
            timeout=args.wait_timeout,
        )
    verification_ok = verification is None or all(check.ok for check in verification)
    all_ok = result.ok and verification_ok

    report: dict[str, Any] = {
        "ok": all_ok,
        "event": {
            "id": event.id,
            "topic": event.topic,
            "source": event.source,
            "sent_at": event.sent_at,
            "data": dict(event.data),
        },
        "deliveries": [
            {
                "repo": str(delivery.repo),
                "ok": delivery.ok,
                "status": delivery.status,
                "error": delivery.error,
            }
            for delivery in result.deliveries
        ],
    }
    if verification is not None:
        report["verification"] = {
            "ok": verification_ok,
            "runs": [check.to_dict() for check in verification],
        }
    if args.report:
        report_path = Path(args.report)
        try:
            if report_path.parent != Path():
                report_path.parent.mkdir(parents=True, exist_ok=True)
            report_path.write_text(
                json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
        except OSError as exc:
            raise EventError(f"cannot write report {report_path}: {exc}") from exc

    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if all_ok else 1

    if not result.deliveries:
        print(f"event id: {event.id}")
        print(f"no subscribers for topic {event.topic}")
        return 0
    print(f"event id: {event.id}")
    for delivery in result.deliveries:
        if delivery.ok:
            print(f"ok   {delivery.repo}")
        else:
            print(f"fail {delivery.repo}: {delivery.error}", file=sys.stderr)
    if verification is not None:
        for check in verification:
            if check.ok:
                suffix = f" {check.url}" if check.url else ""
                print(f"verified {check.repo}: run {check.run_id}{suffix}")
            else:
                print(
                    f"failed verification {check.repo}: "
                    f"{check.error or check.conclusion}",
                    file=sys.stderr,
                )
    return 0 if all_ok else 1


def _cmd_doctor(args: argparse.Namespace) -> int:
    topology = _load_topology(args)
    token = _resolve_token(args, topology) if args.live else None
    if args.live and not token:
        print(
            "error: doctor --live requires a GitHub token; "
            "set REPO_CONNECT_TOKEN, GITHUB_TOKEN, pass --token, "
            "or configure REPO_CONNECT_APP_ID/REPO_CONNECT_APP_PRIVATE_KEY",
            file=sys.stderr,
        )
        return 2
    report = run_doctor(topology, live=args.live, token=token, api_url=args.api_url)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    else:
        for check in report.checks:
            status = "ok  " if check.ok else "fail"
            print(f"{status} {check.name}: {check.message}")
    return 0 if report.ok else 1


def _cmd_verify(args: argparse.Namespace) -> int:
    topology = _load_topology(args)
    token = _resolve_token(args, topology)
    if not token:
        print(
            "error: verify requires a GitHub token; set REPO_CONNECT_TOKEN, "
            "GITHUB_TOKEN, pass --token, or configure GitHub App credentials",
            file=sys.stderr,
        )
        return 2
    results = verify_event(
        topology,
        args.topic,
        args.event_id,
        token=token,
        api_url=args.api_url,
        timeout=args.timeout,
        poll_interval=args.interval,
    )
    ok = all(result.ok for result in results)
    if args.json:
        print(
            json.dumps(
                {
                    "ok": ok,
                    "topic": args.topic,
                    "event_id": args.event_id,
                    "runs": [result.to_dict() for result in results],
                },
                indent=2,
                sort_keys=True,
            )
        )
    else:
        for result in results:
            if result.ok:
                suffix = f" {result.url}" if result.url else ""
                print(f"ok   {result.repo}: run {result.run_id}{suffix}")
            else:
                print(
                    f"fail {result.repo}: {result.error or result.conclusion}",
                    file=sys.stderr,
                )
    return 0 if ok else 1


def _cmd_init(args: argparse.Namespace) -> int:
    target = Path(args.manifest)
    if target.exists() and not args.force:
        raise EventError(
            f"manifest already exists: {target} (pass --force to overwrite)"
        )
    try:
        if target.parent != Path():
            target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(INIT_MANIFEST_TEMPLATE, encoding="utf-8")
    except OSError as exc:
        raise EventError(f"cannot write manifest {target}: {exc}") from exc
    if args.json:
        print(json.dumps({"ok": True, "path": str(target)}, indent=2, sort_keys=True))
    else:
        print(f"wrote starter manifest: {target}")
    return 0


def _cmd_schema(args: argparse.Namespace) -> int:
    schema = json.dumps(manifest_schema(), indent=2, sort_keys=True) + "\n"
    if args.output:
        output_path = Path(args.output)
        try:
            if output_path.parent != Path():
                output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(schema, encoding="utf-8")
        except OSError as exc:
            raise EventError(f"cannot write schema {output_path}: {exc}") from exc
        print(output_path)
    else:
        sys.stdout.write(schema)
    return 0


def _cmd_route(args: argparse.Namespace) -> int:
    topology = _load_topology(args)
    subscribers = topology.subscribers_for(args.topic)
    if args.json:
        print(
            json.dumps(
                {
                    "topic": args.topic,
                    "org": topology.org,
                    "subscribers": [str(repo) for repo in subscribers],
                },
                indent=2,
                sort_keys=True,
            )
        )
    else:
        print(f"{args.topic} ->")
        for repo in subscribers:
            print(f"  {repo}")
    return 0


def _cmd_check_workflows(args: argparse.Namespace) -> int:
    topology = _load_topology(args)
    report = check_local_workflows(topology, args.dir)
    if args.json:
        print(json.dumps(report.to_dict(), indent=2, sort_keys=True))
    else:
        for check in report.checks:
            status = "ok  " if check.ok else "fail"
            print(f"{status} {check.name}: {check.message}")
    return 0 if report.ok else 1


def _cmd_simulate(args: argparse.Namespace) -> int:
    topology = _load_topology(args)
    data = _read_payload(args.payload)
    source = args.source if args.source is not None else os.environ.get("GITHUB_REPOSITORY")
    simulation = simulate(
        topology,
        args.topic,
        data,
        source=source,
        event_id=args.event_id,
        failing_repos=set(args.fail_repo),
        workflows_dir=args.workflows,
    )
    if args.json:
        print(json.dumps(simulation.to_dict(), indent=2, sort_keys=True))
    else:
        print(f"event id: {simulation.event.id}")
        for record in simulation.recorded:
            print(f"simulated {record.repo} ({record.event_type})")
        for delivery in simulation.result.deliveries:
            if delivery.ok:
                print(f"ok   {delivery.repo}")
            else:
                print(f"fail {delivery.repo}: {delivery.error}", file=sys.stderr)
        if simulation.workflows is not None:
            for check in simulation.workflows.checks:
                status = "ok  " if check.ok else "fail"
                print(f"{status} {check.name}: {check.message}")
    return 0 if simulation.ok else 1


def _cmd_dedupe(args: argparse.Namespace) -> int:
    store = FileDedupeStore(args.state, ttl_seconds=args.ttl_seconds)
    if args.check_only:
        is_new = not store.is_seen(args.event_id)
    else:
        is_new = store.check_and_mark(args.event_id)
    if args.json:
        print(
            json.dumps(
                {
                    "event_id": args.event_id,
                    "new": is_new,
                    "duplicate": not is_new,
                    "state": str(Path(args.state)),
                },
                indent=2,
                sort_keys=True,
            )
        )
    else:
        print(f"{'new' if is_new else 'duplicate'}: {args.event_id}")
    return 0 if is_new else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (ManifestError, EventError, AuthError, VerificationError, DedupeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
