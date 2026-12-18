# repo-connect

**Declarative pub/sub connections between GitHub repositories, built on
[`repository_dispatch`](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#repository_dispatch).**

`repo-connect` is a small Python library, CLI, and Nix package. One org-scoped
TOML manifest maps **topics** to the repositories that subscribe to them.
Publishers only name a topic; the library resolves subscribers and fans the
event out over GitHub's REST API. There is no server, database, queue, or
daemon.

```text
publisher repo ──publish(topic, data)──▶ repo-connect manifest
                                              │
                         ┌────────────────────┼────────────────────┐
                         ▼                    ▼                    ▼
                   subscriber A         subscriber B         subscriber C
                   (Actions workflow)   (Actions workflow)   (Actions workflow)
```

## Documentation index

| Document | Contents |
| --- | --- |
| This README | Overview, requirements, quickstart, model, workflow snippets |
| [`docs/SETUP.md`](docs/SETUP.md) | Full requirement matrix, local/Nix/non-Nix setup, VS Code, GitHub connection setup, auth, test pair, verification checklist, troubleshooting |
| [`docs/API.md`](docs/API.md) | Manifest schema, event envelope protocol, CLI reference, Python API, delivery semantics |
| [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) | Nix flake outputs, dev shell/kernel internals, VS Code config, notebook/test details, test repos, layout |
| [`PLAN.md`](PLAN.md) | Prioritized QOL/architecture roadmap and implementation status |
| [`examples/README.md`](examples/README.md) | Example manifests and smoke notebook |

## Requirements

| Goal | Required | Optional / notes |
| --- | --- | --- |
| Library/CLI locally | Nix with flakes **or** Python ≥ 3.11 | `git`; runtime has **no** third-party deps |
| Tests/linters | Nix dev shell **or** `pip install -e ".[dev]"` | `pytest`, `ruff`, `mypy` |
| VS Code notebooks | Nix + flakes, VS Code, extensions in `.vscode/extensions.json` | `direnv` + nix-direnv (recommended); Jupyter stack is in the dev shell |
| Publishing in GitHub Actions | Manifest; token allowed to dispatch to every subscriber; `REPO_CONNECT_TOKEN` secret; Python ≥ 3.11 runner (or Nix) | `gh` CLI for manual runs/secrets |
| Receiving events | Actions enabled; receiver workflow on the subscriber's **default branch** | No token needed on the subscriber side |
| GitHub Enterprise Server | Set `GITHUB_API_URL` or pass `--api-url` (`https://<host>/api/v3`) | Token rules depend on your GHE instance |
| Live notebook cells | `REPO_CONNECT_LIVE=1` plus `REPO_CONNECT_TOKEN` or `GITHUB_TOKEN` | Token must reach the test subscriber |
| Trigger test-pair workflow | Secret `REPO_CONNECT_TOKEN` in `repo-connect-test-publisher` | `gh workflow run` or Actions UI |

Nix flake systems: `x86_64-linux`, `aarch64-linux`, `x86_64-darwin`,
`aarch64-darwin`. The Python package itself works anywhere Python ≥ 3.11 runs.
See [`docs/SETUP.md`](docs/SETUP.md) for the complete checklist and setup walkthrough.

## Quickstart

### Nix (recommended)

```sh
nix develop                 # shell with python, CLI, tests, linters, Jupyter kernel
nix build                   # build package + run tests
nix run .# -- --help
repo-connect validate --manifest examples/repo-connect.toml
```

If you use direnv: `direnv allow` once; entering the directory activates the
dev shell and creates `.direnv/python` and the **repo-connect** Jupyter kernel.

### Without Nix

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"     # Python >= 3.11; runtime has no third-party deps
repo-connect --version
pytest
```

From another project: `pip install "git+https://github.com/Cairnstew-Projects/repo-connect@main"`.
For notebooks without Nix, also install `ipykernel` and register a kernel:
`python -m ipykernel install --user --name repo-connect`.

## Model

- **Org** — every repository defaults to the manifest's `org`; use `owner/repo`
  only for an explicit exception.
- **Topic** — a named event type (for example `repo.released`), sent as
  GitHub's `event_type`. Subscribers trigger on it with
  `on: repository_dispatch: types: [repo.released]`.
- **Subscriber** — a repository in the manifest that listens for a topic. A
  topic's `subscribers` array is the fan-out list.
- **Event** — the envelope placed in `client_payload`:
  `{ "id", "topic", "source", "sent_at", "data" }`. The same envelope and event
  id go to every subscriber. Your JSON lives under `data`; the envelope uses five
  top-level properties (GitHub allows ten) and must be < 64 KB.

Publishers are not registered: any repository with a suitable token can publish
any topic. Adding a connection means editing the manifest and adding a receiver
workflow to the subscriber.

## Manifest

```toml
org = "Cairnstew-Projects"

[[topics]]
name = "repo.released"
subscribers = ["Cairnstew-Projects.github.io"]

[[topics]]
name = "upstream.changed"
subscribers = ["tickerkit", "ticker-ml", "researcher-python"]
```

- Subscriber entries without `/` resolve to `org/entry`; explicit `owner/repo`
  works for cross-org targets.
- Topics: 1–100 chars, start/end alphanumeric, may contain `. _ : - /`.
- Unknown keys, duplicate topics/subscribers, empty subscriber lists, invalid
  repo refs, and invalid topic names fail at load time with `ManifestError`.
- Full schema/validation table: [`docs/API.md`](docs/API.md#manifest-repo-connecttoml).

A topic may declare an optional inline JSON Schema `schema` table; `publish`,
dry-run and `simulate` validate `Event.data` before sending and fail with
`EventSchemaError` on mismatch. Supported subset is documented in
[`docs/API.md`](docs/API.md#event-data-schemas).

## P2 capabilities (offline / pluggable)

- **Offline simulator:** `repo-connect simulate TOPIC --manifest ... --payload
  '{"version":"1.0.0"}' --workflows .github/workflows` records deliveries with
  `RecordingTransport`, optional `--fail-repo` simulation, and prints human/JSON
  output; no token or network needed.
- **Receiver dedupe:** `FileDedupeStore(path, ttl_seconds=...)` or
  `repo-connect dedupe EVENT_ID --state PATH [--ttl-seconds N] [--check-only]`
  (exit 0 new, 1 duplicate). Use in receivers that need idempotency.
- **Alternative transports:** pass `WebhookTransport("https://.../{owner}/{name}")`
  or `OutboxTransport("outbox.jsonl")` or `RecordingTransport()` to `publish()`;
  they implement the same `Transport` protocol as `GitHubTransport`.

## Minimal GitHub setup

### 1. Subscriber: add a receiver workflow

Render and commit the generated workflow to the subscriber's default branch:

```sh
repo-connect render repo.released --manifest repo-connect.toml \
  > .github/workflows/on-repo-released.yml
```

It triggers on `repository_dispatch` type `repo.released`, logs
`github.event.client_payload`, and starts with `permissions: contents: read`.
The generated workflow sets `run-name` to include the event id for traceability.
Add your handling steps after the logging step (receivers can parse the envelope
with `Event.from_client_payload(...)`). Check wiring without dispatching via
`repo-connect doctor --live`.

### 2. Authentication: token and secret

The token needs write access to repository contents on **every subscriber**
(`POST /repos/{owner}/{repo}/dispatches`):

- classic PAT: `repo` scope;
- fine-grained PAT: `Contents: read and write` on each subscriber;
- GitHub App installation token: `Contents: read and write` on each subscriber.

The automatic `GITHUB_TOKEN` is scoped to the publishing repo and cannot
dispatch to other repositories. Store the token as `REPO_CONNECT_TOKEN`:

```sh
gh secret set REPO_CONNECT_TOKEN --repo Cairnstew-Projects/my-publisher
```

CLI lookup order: `--token`, `$REPO_CONNECT_TOKEN`, then `$GITHUB_TOKEN`.
`publish`, `doctor --live`, and `verify` can instead mint a GitHub App
installation token with `--app-id`/`--app-private-key` (or
`REPO_CONNECT_APP_ID`/`REPO_CONNECT_APP_PRIVATE_KEY`; optional
`--installation-id`/`REPO_CONNECT_INSTALLATION_ID`, otherwise resolved from the
manifest `org`). Local App JWT signing uses the `openssl` executable.
For org-scale pub/sub with many publishers and subscribers, use one installed
GitHub App and mint short-lived installation tokens in workflows instead of
creating credentials per repo connection — see
[`docs/SETUP.md`](docs/SETUP.md#github-app-for-many-repos-recommended).

### 3. Publisher: dispatch an event

The simplest path is the reusable workflow in this repository:

```yaml
jobs:
  publish:
    uses: Cairnstew-Projects/repo-connect/.github/workflows/publish.yml@main
    with:
      topic: repo.released
      manifest: repo-connect.toml
      payload: '{"version":"1.2.3"}'
    secrets:
      token: ${{ secrets.REPO_CONNECT_TOKEN }}
```

Or the composite action directly after checkout/setup-python:

```yaml
- uses: actions/checkout@v4
- uses: actions/setup-python@v5
  with:
    python-version: "3.12"
- uses: Cairnstew-Projects/repo-connect@main
  with:
    topic: repo.released
    manifest: repo-connect.toml
    payload: '{"version":"1.2.3"}'
    token: ${{ secrets.REPO_CONNECT_TOKEN }}
```

Or inline steps:

```yaml
- uses: actions/checkout@v4

- uses: actions/setup-python@v5
  with:
    python-version: "3.12"

- run: python -m pip install "git+https://github.com/Cairnstew-Projects/repo-connect@main"

- name: Publish repo.released
  env:
    REPO_CONNECT_TOKEN: ${{ secrets.REPO_CONNECT_TOKEN }}
    GITHUB_REPOSITORY: ${{ github.repository }}
    PAYLOAD: ${{ inputs.payload }}
  run: |
    repo-connect validate --manifest repo-connect.toml
    repo-connect publish repo.released \
      --manifest repo-connect.toml \
      --source "$GITHUB_REPOSITORY" \
      --payload "$PAYLOAD"
```

Or from Python:

```python
from repo_connect import Event, GitHubTransport, Topology, publish

topology = Topology.load("repo-connect.toml")
event = Event(topic="repo.released", source="Cairnstew-Projects/tickerkit",
              data={"version": "1.2.3"})
result = publish(topology, event, transport=GitHubTransport(token))
for delivery in result.deliveries:
    print(delivery.repo, delivery.ok, delivery.error)
result.raise_for_failures()
```

Dry-run locally (no token, no network):

```sh
repo-connect publish repo.released --manifest repo-connect.toml \
  --dry-run --payload '{"version":"1.2.3"}'
```

Full workflow recipes, step summaries, run-name verification, and receiver
parsing are in [`docs/SETUP.md`](docs/SETUP.md) and [`docs/API.md`](docs/API.md).

## CLI summary

```text
repo-connect [--manifest PATH | --manifest-repo OWNER/NAME] [--json] validate
repo-connect [--manifest PATH | --manifest-repo OWNER/NAME] [--json] topics
repo-connect [--manifest ...] [--json] render [TOPIC] [--all]
            [--output-dir DIR] [--name NAME] [--runs-on LABEL]
repo-connect [--manifest ...] [--json] publish TOPIC [--payload JSON|@FILE|-]
            [--source REPO] [--event-id ID] [--token TOKEN] [--api-url URL]
            [--retries N] [--max-workers N] [--report PATH]
            [--wait] [--wait-timeout SECS] [--dry-run]
            [--app-id ID] [--app-private-key PEM] [--installation-id ID]
repo-connect [--manifest ...] [--json] doctor [--live] [--token TOKEN]
            [--api-url URL] [--app-id ID] [--app-private-key PEM] ...
repo-connect [--manifest ...] [--json] verify TOPIC --event-id ID
            [--token TOKEN] [--api-url URL] [--timeout SECS] [--interval SECS]
repo-connect [--manifest PATH] init [--force]
repo-connect schema [--output PATH]
repo-connect [--manifest ...] [--json] route TOPIC
repo-connect [--manifest ...] [--json] check-workflows [--dir DIR]
repo-connect [--manifest ...] [--json] simulate TOPIC [--payload JSON|@FILE|-]
            [--source REPO] [--event-id ID] [--fail-repo REPO]...
            [--workflows DIR]
repo-connect dedupe EVENT_ID [--state PATH] [--ttl-seconds N] [--check-only]
            [--json]
```

Remote manifest flags: `--manifest-repo owner/name` (or
`$REPO_CONNECT_MANIFEST_REPO`), `--manifest-ref` (`$REPO_CONNECT_MANIFEST_REF`,
default `main`), `--manifest-path` (`$REPO_CONNECT_MANIFEST_PATH`, default
`repo-connect.toml`). These fetch `repo-connect.toml` via the GitHub contents
API instead of a local path.

- `validate`: parse/validate manifest; exit 2 on config errors. `--json` emits
  `{ok, org, topics, subscription_count}`.
- `topics`: list topics and resolved subscribers. `--json` emits `{org, topics}`.
- `render`: print a receiver workflow for a manifest topic. Rendered workflows
  include `run-name: "<topic> ${{ github.event.client_payload.id }}"` by default.
  `--all` renders every topic; `--output-dir DIR` writes deterministic
  `on-<slug>.yml` files and prints their paths.
- `publish`: fan out to all subscribers, attempt every target, exit 1 if any
  delivery fails. Prints `event id: <id>` (set yours with `--event-id`).
  `--json` emits `{ok, event, deliveries}`; `--dry-run` prints a JSON
  plan with `event_id`, `event_type`, `targets`, and `client_payload`.
  `--retries N` retries transient errors (429/5xx/network, honoring
  `Retry-After`); `--wait [--wait-timeout SECS]` waits for subscriber Actions
  runs matching the event id and verifies `conclusion == success`.
- `doctor`: offline checks (manifest + render) and with `--live` checks repo
  access/default branch and receiver workflow trigger presence using a token
  (read-only; never dispatches). Exit 1 if any check fails; 2 on missing live token.
- `verify TOPIC --event-id ID`: standalone run verification against subscribers'
  Actions runs; exit 1 on failure/timeout.
- `route TOPIC`: list resolved subscribers for a topic (human or `--json`).
- `check-workflows [--dir DIR]`: locally check that workflow files contain
  `repository_dispatch` for every manifest topic (default `.github/workflows`).
- `doctor` also reports cross-org subscribers and, with an App installation
  token, checks installation repo coverage.
- `init [--force]`: write a starter manifest to `--manifest` path.
- `schema [--output PATH]`: print/write the manifest JSON Schema (also checked in
  at `schema/repo-connect.schema.json`).
- `publish --max-workers N`: bounded parallel fan-out preserving manifest order;
  `--report PATH` writes the JSON receipt (including verification when `--wait`).
- Receiver helper: `uses: Cairnstew-Projects/repo-connect/receiver@main` validates
  `github.event.client_payload` and exposes `topic`, `event_id`, `source`,
  `sent_at`, `data` outputs.
- `simulate TOPIC`: offline recording-transport simulation with optional
  simulated target failures (`--fail-repo`) and local workflow drift check
  (`--workflows DIR`), no token/network required.
- `dedupe EVENT_ID --state PATH`: file-backed seen-event-id store (TTL,
  `--check-only`); exit 0 if new, 1 if duplicate. Also `FileDedupeStore` in Python.
- **Typed events**: topics may declare an optional inline JSON Schema
  `schema = { type = "object", ... }`; `publish`/dry-run/simulate validate
  `Event.data` before sending (`EventSchemaError`).
- **Alternative transports** (`repo_connect.transports`): `RecordingTransport`,
  `WebhookTransport` (generic HTTP POST with URL template), `OutboxTransport`
  (append JSONL); pass any `Transport` to `publish()`.
- Defaults: `--manifest` = `$REPO_CONNECT_MANIFEST` or `./repo-connect.toml`;
  `--source` = `$GITHUB_REPOSITORY`; `--api-url` = `$GITHUB_API_URL` or
  `https://api.github.com`; token = `--token`, `$REPO_CONNECT_TOKEN`,
  `$GITHUB_TOKEN`, or GitHub App credentials.

See [`docs/API.md`](docs/API.md#cli-reference) for options, exit codes, and
delivery semantics (best-effort per target, no retries/dedupe yet).

## VS Code + notebooks

1. `direnv allow` (or `nix develop`).
2. Open the repo in VS Code; install extensions from `.vscode/extensions.json`:
   `ms-python.python`, `ms-toolsai.jupyter`, `mkhl.direnv`, `jnoortheen.nix-ide`.
3. `.vscode/settings.json` already selects `${workspaceFolder}/.direnv/python`,
   sets the notebook root to the workspace, adds `src` to analysis paths, and
   enables pytest on `tests`.
4. Open `examples/repo_connect_smoke.ipynb`, choose the **repo-connect** kernel,
   and Run All. Offline cells need no token; live cells are gated on
   `REPO_CONNECT_LIVE=1` and a token.

The flake dev shell provides `python` with `PYTHONPATH=src`, `pytest`, `ruff`,
`mypy`, `pip`, `ipykernel`, `ipywidgets`, `jupyterlab`, `notebook`, `nbformat`,
`nbconvert`, and `nbclient`. The shellHook writes `.direnv/python` and links
`~/.local/share/jupyter/kernels/repo-connect` to the generated kernel spec.
Kernel internals are in [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md).

Browser UI / headless verification:

```sh
nix develop -c jupyter lab examples/repo_connect_smoke.ipynb
nix develop -c jupyter nbconvert --to notebook --execute \
  examples/repo_connect_smoke.ipynb --stdout > /dev/null
```

## Live test pair

Dedicated safe test repositories in `Cairnstew-Projects`:

| Role | Repository | Details |
| --- | --- | --- |
| Publisher | `repo-connect-test-publisher` | `repo-connect.toml` maps `repo-connect.test` → subscriber; `.github/workflows/publish-test.yml` runs on `workflow_dispatch` with input `payload`; uses secret `REPO_CONNECT_TOKEN` |
| Subscriber | `repo-connect-test-subscriber` | `.github/workflows/on-repo-connect-test.yml` listens for `repository_dispatch` `repo-connect.test`, verifies envelope, writes run summary, sets `run-name` to include event id |

Trigger Action-to-Action:

```sh
gh workflow run publish-test.yml \
  --repo Cairnstew-Projects/repo-connect-test-publisher \
  -f payload='{"from":"repo1-action"}'
gh run list --repo Cairnstew-Projects/repo-connect-test-subscriber --limit 3
```

The notebook focuses on this pair: manifest routing, envelope round-trip,
workflow trigger render, fake-transport fan-out, and opt-in live dispatch+verify.
`examples/test-repos.toml` holds the topology; `examples/repo-connect.toml` is an
org-wide sample. Full details in [`docs/SETUP.md`](docs/SETUP.md#5-live-test-pair-and-notebook)
and [`examples/README.md`](examples/README.md).

## Development

```sh
nix develop -c pytest
nix develop -c ruff check src tests
nix develop -c mypy src
nix build
```

Tests are offline (41 tests) and monkeypatch `urlopen` for transport tests.
See [`docs/DEVELOPMENT.md`](docs/DEVELOPMENT.md) for layout, dev shell/kernel
internals, extension points, and test-repo workflow details.

## Troubleshooting

Common fixes (no token, 403/404 from GitHub, workflow not running, kernel
missing, wrong interpreter, payload limits) are documented in
[`docs/SETUP.md`](docs/SETUP.md#7-troubleshooting).
