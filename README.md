# repo-connect

**Declarative pub/sub connections between GitHub repositories, built on
[`repository_dispatch`](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#repository_dispatch).**

`repo-connect` is a small Python library, CLI, and Nix package. One org-scoped
TOML manifest maps **topics** to the repositories that subscribe to them.
Publishers only name a topic; the library resolves subscribers and fans the
event out over GitHub's REST API. There is no server, database, or queue.

```text
publisher repo ──publish(topic, data)──▶ repo-connect manifest
                                              │
                         ┌────────────────────┼────────────────────┐
                         ▼                    ▼                    ▼
                   subscriber A         subscriber B         subscriber C
                   (Actions workflow)   (Actions workflow)   (Actions workflow)
```

## Model

- **Org** — every repository defaults to the manifest's `org`; use
  `owner/repo` only for an explicit exception.
- **Topic** — a named event type (for example `repo.released`). It is sent as
  GitHub's `event_type`, so subscribers trigger on it with
  `on: repository_dispatch: types: [repo.released]`.
- **Subscriber** — a repository in the manifest that listens for a topic. A
  topic's `subscribers` array is the fan-out list.
- **Event** — `repo-connect`'s envelope placed in `client_payload`:
  `{ "id", "topic", "source", "sent_at", "data" }`. The same envelope and event
  id are delivered to every subscriber. Your JSON goes under `data` (the
  envelope uses five top-level properties; GitHub allows ten and fewer than
  64 KB).

Publishers are not registered: any repository with a suitable token can publish
any topic. Adding a connection is editing the manifest and adding a receiver
workflow to the subscriber.

## Manifest

Put `repo-connect.toml` wherever your workflows can check it out (usually a
small central repo or the publisher repo):

```toml
org = "Cairnstew-Projects"

[[topics]]
name = "repo.released"
subscribers = ["Cairnstew-Projects.github.io"]

[[topics]]
name = "upstream.changed"
subscribers = ["tickerkit", "ticker-ml", "researcher-python"]
```

Subscriber entries without `/` resolve to `org/entry`. Explicit `owner/repo`
entries are allowed for cross-org targets. Unknown keys, duplicate topics,
duplicate subscribers, invalid repository references, and invalid topic names
are rejected when the manifest is loaded.

## Minimal setup

### 1. Subscriber: add a receiver workflow

Print a minimal workflow and commit it to the subscriber repository:

```sh
repo-connect render repo.released > .github/workflows/on-repo-released.yml
```

Generated output:

```yaml
# Minimal repo-connect receiver workflow for topic repo.released.
name: "repo-connect: repo.released"
on:
  repository_dispatch:
    types:
      - "repo.released"
permissions:
  contents: read
jobs:
  handle:
    runs-on: "ubuntu-latest"
    steps:
      - name: Log repo-connect event
        env:
          REPO_CONNECT_TOPIC: ${{ github.event.action }}
          REPO_CONNECT_PAYLOAD: ${{ toJSON(github.event.client_payload) }}
        run: |
          echo "repo-connect topic: $REPO_CONNECT_TOPIC"
          printf '%s\n' "$REPO_CONNECT_PAYLOAD"
        # Add your handling steps below.
```

The workflow must exist on the repository's default branch. Add your handling
steps after the logging step.

### 2. Publisher: dispatch an event

From a workflow (check out the manifest and install `repo-connect` first):

```yaml
- name: Publish repo.released
  env:
    REPO_CONNECT_TOKEN: ${{ secrets.REPO_CONNECT_TOKEN }}
    GITHUB_REPOSITORY: ${{ github.repository }}
  run: |
    repo-connect publish repo.released \
      --manifest repo-connect.toml \
      --payload '{"version":"1.2.3"}'
```

Or from Python:

```python
from repo_connect import Event, GitHubTransport, Topology, publish

topology = Topology.load("repo-connect.toml")
event = Event(
    topic="repo.released",
    source="Cairnstew-Projects/tickerkit",
    data={"version": "1.2.3"},
)
result = publish(topology, event, transport=GitHubTransport(token))
for delivery in result.deliveries:
    print(delivery.repo, delivery.ok, delivery.error)
result.raise_for_failures()
```

Or dry-run locally without a token or network call:

```sh
repo-connect publish repo.released --dry-run --payload '{"version":"1.2.3"}'
```

Receivers can parse the envelope back in Python:

```python
from repo_connect import Event

event = Event.from_client_payload(
    payload,                       # github.event.client_payload as a dict
    action=github_event_action,    # github.event.action; optional check
)
```

## Authentication

The token must be allowed to dispatch to **every subscriber repository** (the
`POST /repos/{owner}/{repo}/dispatches` endpoint requires write access to
repository contents: classic PAT scope `repo`, or a fine-grained PAT / GitHub
App installation with `Contents: read and write` on the target repositories).

The automatic `GITHUB_TOKEN` is scoped to the workflow's own repository and is
not enough to dispatch to other repositories. Create a GitHub App installation
token or PAT and store it as `REPO_CONNECT_TOKEN`.

Token lookup order in the CLI: `--token`, `$REPO_CONNECT_TOKEN`, then
`$GITHUB_TOKEN`. For GitHub Enterprise set `$GITHUB_API_URL` or `--api-url`.

## CLI

```text
repo-connect [--manifest PATH] validate
repo-connect [--manifest PATH] topics
repo-connect [--manifest PATH] render TOPIC [--name NAME] [--runs-on LABEL]
repo-connect [--manifest PATH] publish TOPIC [--payload JSON|@FILE|-]
            [--source REPO] [--token TOKEN] [--api-url URL] [--dry-run]
```

- `validate` parses the manifest and prints a summary; exits `2` on config
  errors.
- `topics` lists topics and their resolved subscribers.
- `render` prints a receiver workflow for a topic declared in the manifest.
- `publish` fans the event out to all subscribers. It attempts every subscriber
  even if one fails, prints per-target results, and exits `1` if any delivery
  failed. `--payload` defaults to `{}`; `@file` reads a file; `-` reads stdin.
- `--manifest` defaults to `$REPO_CONNECT_MANIFEST` or `./repo-connect.toml`.
- `--source` defaults to `$GITHUB_REPOSITORY`.

## Delivery semantics

- One `Event` = one envelope shared by all subscribers (same `id`, `sent_at`).
- Fan-out is best-effort per target: a failed dispatch does not stop later
  targets. Each target yields a `DeliveryResult` (`status`, `error`, `ok`).
- GitHub returns `204 No Content` on success; network errors and non-2xx
  responses become `DispatchError` entries.
- No retries, persistence, or deduplication yet; the event `id` is there so a
  future retry layer can deduplicate.
- `repository_dispatch` runs the subscriber workflow from its default branch.

## Nix

```sh
nix build                      # package + test run
nix run .# -- topics --manifest examples/repo-connect.toml
nix develop                    # Python + pytest, ruff, mypy (PYTHONPATH=src)
```

Flake outputs: `packages.default` / `packages.repo-connect`,
`apps.default`, `overlays.default` (adds `repo-connect` to `pkgs`),
`devShells.default`, and `checks.default`. The package is a standard
`buildPythonPackage` with no runtime third-party dependencies.

## Development

```sh
nix develop -c pytest
nix develop -c ruff check src tests
nix develop -c mypy src
```

Layout:

```text
src/repo_connect/event.py       Event envelope + GitHub limits
src/repo_connect/manifest.py    Topology manifest model + validation
src/repo_connect/dispatch.py    Transport, GitHub REST client, fan-out
src/repo_connect/render.py      Receiver workflow rendering
src/repo_connect/cli.py         argparse CLI
nix/default.nix                 Nix package
```

## Example

See [`examples/repo-connect.toml`](examples/repo-connect.toml) for an
org-wide sample covering the `Cairnstew-Projects` repositories.
