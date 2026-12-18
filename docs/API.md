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
| `schema` | table/object | no | Optional inline JSON Schema validating `Event.data` (see Event data schemas) |

Unknown keys at any level are rejected. `Topology.load(path)` wraps file/TOML
errors as `ManifestError`. `Topology.from_toml(text)` and
`Topology.from_dict(data)` are available for tests/embedding.
`Topology.from_github(repo, path="repo-connect.toml", ref="main", *, token=None,
api_url=..., timeout=30.0)` fetches the file through the GitHub contents API
(raw media type) and accepts PEM/public/private-repo tokens; CLI flags are
`--manifest-repo owner/name` (or env `REPO_CONNECT_MANIFEST_REPO`),
`--manifest-path` (env `REPO_CONNECT_MANIFEST_PATH`), and `--manifest-ref`
(env `REPO_CONNECT_MANIFEST_REF`, default `main`). Remote manifest fetches use
`$REPO_CONNECT_TOKEN`/`$GITHUB_TOKEN` (or a static `--token` on commands that
have it); App token minting is wired into `publish`/`doctor`/`verify`.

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
- `Topic(name, subscribers, schema=None)`; optional inline `schema` mapping.

### Event data schemas

A topic can declare an optional JSON Schema inline:

```toml
[[topics]]
name = "repo.released"
subscribers = ["site"]
schema = { type = "object", required = ["version"],
  properties = { version = { type = "string" } },
  additionalProperties = false }
```

`repo_connect.eventschema` validates `Event.data` in `publish` (including CLI
dry-run and `simulate`) before serialization/dispatch. Supported subset:
`type` (object/array/string/integer/number/boolean/null), `required`,
`properties`, `additionalProperties` (bool/schema), `items`, `minItems`,
`maxItems`, `minLength`, `maxLength`, `pattern`, `minimum`, `maximum`,
`exclusiveMinimum`, `exclusiveMaximum`, `enum`, `const`, `allOf`/`anyOf`/`oneOf`,
and local `$ref` (`#/...`). Functions: `validation_errors(schema, data)`,
`validate_event_data(schema, data)` (raises `EventSchemaError`, subclass of
`EventError`), `load_schema_file(path)`. External JSON Schema files can be loaded
with `load_schema_file` and assigned programmatically to `Topic.schema`.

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
- `run-name` defaulting to `<topic> ${{ github.event.client_payload.id }}` so
  Runs are searchable by event id;
- `on: repository_dispatch: types: [<quoted topic>]`;
- `permissions: contents: read`;
- one job logging `github.event.action` and `github.event.client_payload`.

`workflow_filename(topic)` returns the deterministic `on-<slug>.yml` name used
by `render --output-dir`.

The CLI `render` command validates that the topic exists in the manifest before
printing. `render --all` renders every topic; `--output-dir DIR` writes files
and prints their paths; `--name` applies only to a single topic. The generated
file is a starting point; add handling steps after the logging step. The
renderer does not include checkout or arbitrary user steps.

## CLI reference

```text
repo-connect [--version] [--manifest PATH] COMMAND ...
```

Global options: `--manifest` defaults to `$REPO_CONNECT_MANIFEST` or
`./repo-connect.toml`; `--manifest-repo owner/name` + `--manifest-ref` +
`--manifest-path` load a remote manifest instead; `--json` emits machine-readable
output on stdout for supported commands. Subcommands also accept these flags
after the command (overrides the global value). Auth flags on
`publish`/`doctor`/`verify`: `--token`, `--app-id`, `--app-private-key`,
`--installation-id` (env `REPO_CONNECT_APP_ID`, `REPO_CONNECT_APP_PRIVATE_KEY`,
`REPO_CONNECT_INSTALLATION_ID`; static token takes precedence over App).

| Command | Arguments / options | Behavior |
| --- | --- | --- |
| `validate` | `--manifest`, `--json` | Parse/validate manifest; human summary or JSON `{ok, org, topics, subscription_count}`; exit 2 on error |
| `topics` | `--manifest`, `--json` | Human `<topic>\t<subscribers>` lines or JSON `{org, topics:[{name, subscribers}]}` |
| `render` | `TOPIC` or `--all`; `--name NAME` (single topic only), `--runs-on LABEL`, `--output-dir DIR`, `--manifest`, `--json` | Validate topic(s) exist; print/write receiver YAML. `--output-dir` writes `on-<slug>.yml`; `--json` emits `{workflows:[{topic, path, workflow}]}` |
| `publish TOPIC` | `--payload JSON\|@FILE\|-` (default `{}`), `--source REPO`, `--event-id ID`, `--token TOKEN`, `--api-url URL`, `--retries N`, `--max-workers N`, `--report PATH`, `--wait`, `--wait-timeout SECS`, `--dry-run`, auth flags, `--manifest`/remote, `--json` | Create `Event`, resolve subscribers, dispatch. `--source` defaults to `$GITHUB_REPOSITORY`; `--event-id` overrides generated UUID; `--api-url` defaults to `$GITHUB_API_URL` or `https://api.github.com`; `--dry-run` prints JSON `{event_id, event_type, targets, client_payload}` without network/token; `--wait` polls subscriber runs by event id and adds `verification` to JSON / `verified` lines to human output; `--max-workers` bounds concurrency; `--report` writes JSON receipt |
| `doctor` | `--live`, `--token`, auth flags, `--api-url URL`, `--manifest`/remote, `--json` | Offline checks `manifest` + `render`, plus cross-org `scope` notice when applicable; `--live` also checks subscriber repo access/default branch, receiver workflow presence on the default branch, and App installation coverage (`installation/repositories`; skipped as ok for non-App tokens). Read-only. Exit 1 if any check fails, 2 for missing live token |
| `verify TOPIC --event-id ID` | `--token`, auth flags, `--api-url URL`, `--timeout SECS`, `--interval SECS`, `--manifest`/remote, `--json` | Wait for each subscriber workflow run whose display title contains the event id; report `ok`, run id/url, status, conclusion; exit 1 on any failed/missing/timeout |
| `init` | `--force`, `--manifest PATH`, `--json` | Write starter `repo-connect.toml`; refuses existing file unless `--force` |
| `schema` | `--output PATH` | Print or write the manifest JSON Schema (`manifest_schema()` / `schema/repo-connect.schema.json`) |
| `route TOPIC` | `--manifest`/remote, `--json` | Print resolved subscriber list for the topic |
| `check-workflows` | `--dir DIR` (default `.github/workflows`), `--manifest`/remote, `--json` | Check local `.yml`/`.yaml` files contain `repository_dispatch` + the topic string for every manifest topic; exit 1 on missing match |
| `simulate TOPIC` | `--payload JSON\|@FILE\|-`, `--source`, `--event-id`, `--fail-repo REPO` (repeatable), `--workflows DIR`, `--manifest`/remote, `--json` | Offline simulation using `RecordingTransport`; optionally simulate failures and run local workflow drift check; exit 1 if simulation/workflows fail |
| `dedupe EVENT_ID` | `--state PATH` (default `repo-connect-dedupe.json`), `--ttl-seconds N`, `--check-only`, `--json` | Check/record event id in `FileDedupeStore`; exit 0 if new, 1 if duplicate |

`publish` behavior:

- Token lookup: `--token`, `$REPO_CONNECT_TOKEN`, `$GITHUB_TOKEN`; missing token
  exits 2 with `error: no GitHub token...`.
- Payload: JSON object; `@path` reads a file; `-` reads stdin; non-object or
  invalid JSON raises `EventError` (exit 2).
- Prints `event id: <id>` and `ok   <repo>` per successful delivery; failures go
  to stderr as `fail <repo>: <error>`; exits `1` if any delivery failed.
- `--wait` waits for each subscriber's Actions run (matched by `event id` in the
  generated `run-name` display title) and fails if any conclusion is not
  `success`; `--wait-timeout` controls per-subscriber timeout.
- `--retries` controls retries for transient errors (429/500/502/503/504 and
  network errors); retry delay honors `Retry-After` or exponential backoff.
- `--json` prints `{ok, event:{id, topic, source, sent_at, data}, deliveries:[{repo, ok, status, error}]}` (plus `verification:{ok,runs}` when `--wait`).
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
- `publish(topology, event, *, transport, max_workers=1) -> PublishResult`;
  `max_workers > 1` uses a bounded thread pool and preserves manifest order in
  `deliveries`; values < 1 raise `ValueError`.
- `manifest_schema()` / `INIT_MANIFEST_TEMPLATE` in `repo_connect.schema`.
- `simulate(topology, topic, data=None, *, source=None, event_id=None,
  failing_repos=None, workflows_dir=None)` returning `SimulationResult` (`ok`,
  `event`, `result`, `recorded`, `workflows`, `.to_dict()`).
- Dedupe: `FileDedupeStore(path, *, ttl_seconds=None, clock=time.time)` with
  `is_seen`, `mark`, `check_and_mark`, `seen_ids`; `DedupeError`.
- Alternative transports (`repo_connect.transports`): `RecordingTransport`
  (`deliveries`, `failing_repos`) + `RecordedDelivery`; `WebhookTransport`
  (`url_template` with `{repo}/{owner}/{name}`, optional bearer token/headers);
  `OutboxTransport(path)` appends JSONL records.
- `PublishResult` (`event`, `deliveries`, `.ok`, `.failures`, `.delivered_to`,
  `.raise_for_failures()`) and `DeliveryResult` (`repo`, `status`, `error`,
  `.ok`).
- `render_receiver_workflow(...)`, `workflow_filename(topic)`.
- `run_doctor(topology, *, live=False, token=None, api_url=..., timeout=30.0)`
  returning `DoctorReport` (`org`, `checks`, `.ok`, `.to_dict()`) with `Check`
  entries (`name`, `ok`, `message`, `details`); `GitHubReadError` for failed
  read-only API calls. `check_local_workflows(topology, directory)` returns a
  `DoctorReport` for local workflow files.
- Auth (`repo_connect.auth`, also exported): `TokenProvider` protocol,
  `StaticTokenProvider`, `GitHubAppTokenProvider(app_id, private_key,
  installation_id=None, owner=None, ...)`, `make_app_jwt`, `load_private_key`,
  `AuthError`. App JWTs use RS256 signed via `openssl` (temp 0600 key file);
  installation ids resolve from `--installation-id` or org/user installation
  endpoint; installation access tokens cache until shortly before expiry.
- Verification (`repo_connect.verify`): `wait_for_run(repo, event_id, *, token,
  api_url, timeout, poll_interval)`, `verify_event(topology, topic, event_id,
  *, token, ...)`, `RunCheck.to_dict()`, `VerificationError`. READ-ONLY Actions
  API; requires `Actions: read` for fine-grained/App tokens.
- Errors: `EventError`, `ManifestError`, `DispatchError`, `PublishError`,
  `AuthError`, `VerificationError`, `GitHubReadError`.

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
- `GitHubTransport` supports `retries` (default 2), exponential `backoff`
  (default 1s), and `Retry-After`; transient HTTP 429/500/502/503/504 and network
  errors retry, while 4xx auth/not-found fail immediately.
- Fan-out is sequential by default (`max_workers=1`) and can use bounded
  concurrency with `publish(..., max_workers=N)` / `--max-workers N`, preserving
  manifest order in the returned results.
- No persistence, ordering guarantee, or deduplication layer is implemented;
  run execution is GitHub Actions' responsibility. `Event.id` is available for
  deduplication and is used by `verify`/`--wait` to match runs via `run-name`.
- `verify_event`/`wait_for_run` read Actions runs (`event=repository_dispatch`)
  and match `display_title` containing the event id; they wait for
  `status == completed` and treat conclusion `success` as ok.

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