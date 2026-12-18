# Reference: manifest, protocol, CLI and Python API

## Manifest (`repo-connect.toml`)

Top-level table:

| Key | Type | Required | Rules |
| --- | --- | --- | --- |
| `org` | string | yes | GitHub owner for short repo names; starts alphanumeric, then alphanumerics/`._-` |
| `topics` | array of tables | no (defaults empty) | Array-of-tables (`[[topics]]`) |

Each `[[topics]]` entry:

| Key | Type | Required | Rules |
| --- | --- | --- | --- |
| `name` | string | yes | Valid `repository_dispatch` event type; 1–100 chars; starts/ends alphanumeric; middle may contain `. _ : - /`; unique |
| `subscribers` | array of strings | yes | Non-empty, no duplicates; each `repo` (inherits `org`) or `owner/repo`; repo name chars `A-Za-z0-9._-`, not `.`/`..` |

Unknown keys at any level are rejected. `Topology.load(path)` wraps file/TOML
errors as `ManifestError`. `Topology.from_toml(text)` and
`Topology.from_dict(data)` are available for tests/embedding.

```toml
org = "Cairnstew-Projects"

[[topics]]
name = "repo.released"
subscribers = ["Cairnstew-Projects.github.io", "docs"]

[[topics]]
name = "upstream.changed"
subscribers = ["tickerkit", "Other-Org/external"]
```

Validation summary:

- `ManifestError` for unreadable files, invalid TOML, missing/invalid `org`,
  unknown keys, non-array `topics`, non-string topic name, invalid/duplicate
  topic, empty/non-array `subscribers`, non-string subscriber, invalid repo
  reference, duplicate subscribers.
- `Topology.subscribers_for(topic)` raises `ManifestError` listing known topics
  if the topic is absent.
- `RepoRef(owner, name)` validates its parts; `str(ref)`/`ref.full_name` returns
  `owner/name`.

## Event envelope protocol

`Event` is an immutable dataclass serialised into GitHub's `client_payload`:

| Envelope key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `id` | string | UUID4 | Delivery id shared by every subscriber |
| `topic` | string | required | Topic / `event_type` |
| `source` | string or null | `None` | Publisher repo (`owner/repo` convention) |
| `sent_at` | string | UTC ISO-8601 (`Z`) | Event creation time |
| `data` | JSON object | `{}` | Caller payload, nested under one key |

GitHub limits enforced by `Event.to_client_payload()`:

- `event_type` (topic) ≤ 100 characters (regex above).
- `client_payload` has 5 top-level properties (GitHub allows 10).
- Serialized `client_payload` must be < 64 KB UTF-8; JSON-serialisable only.
- Violations raise `EventError` before any HTTP request.

On GitHub's side:

- `repository_dispatch` runs workflows whose `on.repository_dispatch.types`
  includes the topic (workflow must exist on the default branch).
- `github.event.action` is the topic (`event_type`).
- `github.event.client_payload` is the envelope object above.

`Event.from_client_payload(payload, action=None)` validates shape and types,
uses `action` as topic if `topic` is absent, and raises `EventError` if
`action` disagrees with `topic`.

## Workflow rendering (`repo-connect render`)

`render_receiver_workflow(topic, *, workflow_name=None, runs_on="ubuntu-latest")`
returns YAML with:

- `name` defaulting to `repo-connect: <topic>`;
- `on: repository_dispatch: types: [<quoted topic>]`;
- `permissions: contents: read`;
- one job logging `github.event.action` and `github.event.client_payload`.

The CLI `render` command validates that the topic exists in the manifest before
printing. The generated file is a starting point; add handling steps after the
logging step. The renderer does not include checkout or arbitrary user steps.

## CLI reference

```text
repo-connect [--version] [--manifest PATH] COMMAND ...
```

Global `--manifest` defaults to `$REPO_CONNECT_MANIFEST` or
`./repo-connect.toml`; subcommands also accept `--manifest` after the command
(overrides the global value).

| Command | Arguments / options | Behavior |
| --- | --- | --- |
| `validate` | `--manifest` | Parse/validate manifest; print `ok: N topic(s), M subscription(s) in org X`; exit 2 on error |
| `topics` | `--manifest` | Print `<topic>\t<comma-separated resolved subscribers>` per topic |
| `render TOPIC` | `--name NAME`, `--runs-on LABEL`, `--manifest` | Validate topic exists; print receiver workflow YAML |
| `publish TOPIC` | `--payload JSON\|@FILE\|-` (default `{}`), `--source REPO`, `--token TOKEN`, `--api-url URL`, `--dry-run`, `--manifest` | Create `Event`, resolve subscribers, dispatch. `--source` defaults to `$GITHUB_REPOSITORY`; `--api-url` defaults to `$GITHUB_API_URL` or `https://api.github.com`; `--dry-run` prints JSON (`event_type`, `targets`, `client_payload`) without network/token |

`publish` behavior:

- Token lookup: `--token`, `$REPO_CONNECT_TOKEN`, `$GITHUB_TOKEN`; missing token
  exits 2 with `error: no GitHub token...`.
- Payload: JSON object; `@path` reads a file; `-` reads stdin; non-object or
  invalid JSON raises `EventError` (exit 2).
- Prints `ok   <repo>` per successful delivery; failures go to stderr as
  `fail <repo>: <error>`; exits `1` if any delivery failed.
- Zero subscribers is impossible in a manifest (topics require non-empty
  subscribers); if encountered, prints `no subscribers for topic ...` and exits 0.
- Manifest/event/config errors: print `error: ...` to stderr and exit 2.

## Python API

Exports from `repo_connect`:

- `Event(topic, data={}, source=None, id=<uuid>, sent_at=<utc>)` with
  `.to_client_payload()`, `.from_client_payload(payload, *, action=None)`.
- `validate_topic(topic)` and constants `MAX_EVENT_TYPE_LENGTH`,
  `MAX_CLIENT_PAYLOAD_BYTES`, `MAX_CLIENT_PAYLOAD_PROPERTIES`.
- `RepoRef(owner, name)` with `.parse(value, default_owner=...)`,
  `.full_name`, `__str__`.
- `Topic(name, subscribers)` and `Topology(org, topics)` with
  `.from_toml(text)`, `.from_dict(data)`, `.load(path)`, `.topic_names`,
  `.subscribers_for(topic)`.
- `GitHubTransport(token, *, api_url="https://api.github.com", timeout=30.0)`
  implementing the `Transport` protocol
  `dispatch(repo, event_type, client_payload) -> None`.
- `publish(topology, event, *, transport) -> PublishResult`.
- `PublishResult` (`event`, `deliveries`, `.ok`, `.failures`, `.delivered_to`,
  `.raise_for_failures()`) and `DeliveryResult` (`repo`, `status`, `error`,
  `.ok`).
- `render_receiver_workflow(...)`.
- Errors: `EventError`, `ManifestError`, `DispatchError`, `PublishError`.

### Transport / delivery semantics

- `publish()` validates/serializes the envelope once, then calls
  `transport.dispatch` once per subscriber in manifest order, using the same
  envelope and event id for all.
- Per-target failures are captured and later targets are still attempted. A
  `DispatchError` records its HTTP `status` and message; unexpected exceptions
  are recorded as `<Type>: <message>`. `PublishResult.ok` is true only if all
  deliveries succeeded; `raise_for_failures()` raises `PublishError` containing
  the result.
- `GitHubTransport` sends `POST <api-url>/repos/<owner>/<repo>/dispatches` with
  headers `Accept: application/vnd.github+json`,
  `Authorization: Bearer <token>`, `Content-Type: application/json`,
  `User-Agent: repo-connect`, `X-GitHub-Api-Version: 2022-11-28`, and JSON body
  `{"event_type": <topic>, "client_payload": {...}}`. Success is HTTP
  200/201/202/204 (GitHub returns 204). HTTP/network errors become
  `DispatchError` (HTTP `status` preserved, message extracted from GitHub JSON
  `message` when possible).
- No retries, persistence, ordering guarantee, or deduplication layer is
  implemented; run execution is GitHub Actions' responsibility. `Event.id` is
  available for future deduplication/idempotency.

### Library example

```python
from repo_connect import Event, GitHubTransport, Topology, publish

topology = Topology.load("repo-connect.toml")
event = Event(topic="repo.released", source="Cairnstew-Projects/tickerkit",
              data={"version": "1.2.3"})
result = publish(topology, event, transport=GitHubTransport(token))
result.raise_for_failures()
```

Activity/development cycle: `nix develop -c pytest`, `ruff check src tests`,
`mypy src`; package build runs `pytestCheckHook`. See
[DEVELOPMENT.md](DEVELOPMENT.md) for flake/kernel/notebook internals.