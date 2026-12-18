# Development, Nix and notebook internals

## Nix flake outputs

| Output | What it provides |
| --- | --- |
| `packages.default` / `packages.repo-connect` | Python package built with `buildPythonPackage` (`pyproject = true`, `setuptools`), `pytestCheckHook`, `pythonImportsCheck = ["repo_connect"]`; no runtime deps |
| `apps.default` / `apps.repo-connect` | `repo-connect` CLI from the built package |
| `overlays.default` | Adds `pkgs.repo-connect` via `callPackage ./nix/default.nix` |
| `devShells.default` | Python env + test/lint + Jupyter/notebook stack + kernel symlink + `.direnv/python` |
| `checks.default` / `checks.repo-connect` | Package derivation with tests |

`nix/default.nix` uses `lib.cleanSourceWith` and excludes `.git`, `.direnv`,
caches, `build`, `dist`, and `result` from the source closure.

```sh
nix build
nix flake check
nix run .# -- topics --manifest examples/test-repos.toml
```

## Dev shell details

`flake.nix` defines one Python env (`python3.withPackages`) containing:
`ipykernel`, `ipywidgets`, `jupyterlab`, `nbclient`, `nbconvert`, `nbformat`,
`notebook`, `pip` (needed because VS Code's Jupyter extension probes
`python -m pip list`), `pytest`, `ruff`, and `mypy`.

`shellHook`:

1. unsets `_PYTHON_SYSCONFIGDATA_NAME` / `_PYTHON_HOST_PLATFORM` (leftovers that
   can make `sysconfig` fail in editor-spawned kernels);
2. prepends the env `bin` to `PATH` (so `python`, `pytest`, `jupyter` are the
   flake versions);
3. exports `PYTHONPATH="$PWD/src"` and `REPO_CONNECT_ROOT="$PWD"` so the library
   is imported from the checkout, not a store copy;
4. creates `.direnv/python -> <flake python>` for VS Code's
   `python.defaultInterpreterPath`;
5. links `~/.local/share/jupyter/kernels/repo-connect` to the generated
   kernelspec (replacing symlinks; leaving a real directory untouched). The
   kernelspec is included in the shell closure via `nativeBuildInputs` so the
   direnv GC root keeps it alive.

The kernel launcher is a generated shell script that sets `PYTHONPATH` from
`REPO_CONNECT_ROOT` (falling back to `PWD`) and execs `python -m ipykernel_launcher`.
The display name is `repo-connect (Python <major.minor>)`; the kernelspec name
is `repo-connect` (used by notebook metadata).

## VS Code configuration

- `.vscode/settings.json`: interpreter `.direnv/python`, notebook root
  workspace, analysis extra path `src`, pytest enabled on `tests`, output line
  limit 500, exclude `.direnv`/`.ipynb_checkpoints` from search/watchers.
- `.vscode/extensions.json`: `ms-python.python`, `ms-toolsai.jupyter`,
  `mkhl.direnv`, `jnoortheen.nix-ide`.
- `.envrc`: `watch_file flake.nix flake.lock; use flake`; run `direnv allow`.
- `.gitignore`: ignores `.direnv/`, caches, `result`, `.env`, etc.; commits
  `.vscode` files and example notebook.

## Tests and checks

```sh
nix develop -c pytest
nix develop -c ruff check src tests
nix develop -c mypy src
nix build                         # package build + pytestCheckHook
nix develop -c jupyter nbconvert --to notebook --execute \
  examples/repo_connect_smoke.ipynb --stdout > /dev/null
```

Test files: `tests/test_event.py`, `test_manifest.py`, `test_dispatch.py`,
`test_render.py`, `test_cli.py`, `test_doctor.py`, `test_auth.py`,
`test_verify.py`, `test_eventschema.py`, `test_dedupe.py`, `test_transports.py`,
`test_simulate.py` (101 tests at this revision). They use only `pytest` and stdlib;
transport tests monkeypatch `urllib.request.urlopen`, doctor tests monkeypatch
`doctor._get_json`, auth tests fake JWT signing/request helpers, and verify
tests fake run polling (no network). QOL roadmap/status lives in `PLAN.md`.

## Example notebook

`examples/repo_connect_smoke.ipynb` has 15 cells focused on the test pair
(`repo-connect-test-publisher` → `repo-connect-test-subscriber`, topic
`repo-connect.test`):

1. Imports/constants and repo-root discovery.
2. Loads `examples/test-repos.toml`, asserts routing to the subscriber.
3. Builds an `Event` from the publisher and checks envelope round-trip.
4. Checks payload size/shape guards.
5. Renders and checks the subscriber workflow trigger.
6. Offline fan-out with `RecordingTransport` asserts only the subscriber is
   targeted with the same event id.
7. Live opt-in cells:
   - gated by `REPO_CONNECT_LIVE=1` and `REPO_CONNECT_TOKEN` or `GITHUB_TOKEN`;
   - dispatch through `GitHubTransport`;
   - query `/repos/<subscriber>/actions/runs`, match the event id in
     `display_title` (from the subscriber workflow's `run-name`), poll until
     completed, assert `conclusion == success`.

Offline run is safe for any manifest; live run intentionally triggers only the
dedicated test subscriber workflow. To run live:

```sh
export REPO_CONNECT_LIVE=1
export REPO_CONNECT_TOKEN="$(gh auth token)"
nix develop -c jupyter lab examples/repo_connect_smoke.ipynb
```

## Test repositories in `Cairnstew-Projects`

- `repo-connect-test-publisher`: `repo-connect.toml` maps
  `repo-connect.test` → `repo-connect-test-subscriber`;
  `.github/workflows/publish-test.yml` (`workflow_dispatch`, input `payload`)
  installs this library from GitHub `main`, validates/topics the manifest, and
  publishes using secret `REPO_CONNECT_TOKEN`.
- `repo-connect-test-subscriber`: `.github/workflows/on-repo-connect-test.yml`
  listens for `repository_dispatch` `repo-connect.test`, logs/validates the
  envelope (`topic`, `id`, `data`), writes a step summary, and sets
  `run-name: "repo-connect.test ${{ github.event.client_payload.id }}"`.

Trigger and verify:

```sh
gh workflow run publish-test.yml \
  --repo Cairnstew-Projects/repo-connect-test-publisher \
  -f payload='{"from":"repo1-action"}'
gh run list --repo Cairnstew-Projects/repo-connect-test-publisher --limit 3
gh run list --repo Cairnstew-Projects/repo-connect-test-subscriber --limit 3
```

The publisher's secret currently holds a classic PAT (`repo` scope) for the
test; replace with a least-privilege token/GitHub App when formalizing.

## Repository layout

```text
flake.nix, flake.lock          Nix outputs, dev shell, kernel registration
nix/default.nix                Python package derivation
pyproject.toml                 package metadata, CLI entry point, pytest/ruff/mypy config
src/repo_connect/event.py      Event envelope, limits, validation
src/repo_connect/manifest.py   Topology/RepoRef/Topic, TOML parsing/validation
src/repo_connect/auth.py       token providers + GitHub App JWT/installation tokens
src/repo_connect/dispatch.py   Transport protocol, GitHubTransport, publish fan-out
src/repo_connect/doctor.py     offline + read-only live health checks
src/repo_connect/render.py     receiver workflow renderer + filename helper
src/repo_connect/verify.py     Actions run lookup/wait by event id
src/repo_connect/schema.py     manifest JSON Schema + init template
src/repo_connect/eventschema.py optional JSON Schema validation for Event.data
src/repo_connect/simulate.py   offline recording-transport simulation
src/repo_connect/dedupe.py     file-backed event-id dedupe store
src/repo_connect/transports.py recording/webhook/outbox transports
src/repo_connect/cli.py        argparse CLI
action.yml                     composite publisher action
receiver/action.yml            composite receiver envelope validator
.github/workflows/publish.yml  reusable publisher workflow
schema/repo-connect.schema.json manifest JSON Schema
tests/                         pytest suite (no network)
examples/repo-connect.toml     org-wide example manifest
examples/test-repos.toml       test pair topology
examples/repo_connect_smoke.ipynb  offline + opt-in live notebook test
.envrc, .vscode/               direnv/VS Code setup
docs/                          setup, API reference, development notes
```

## Extension points

- Add another delivery backend (webhook, another forge, queue) by implementing
  the `Transport` protocol and passing it to `publish()`.
- Add schema/validation for `Event.data` at the caller level; the library keeps
  `data` arbitrary JSON to stay generic.
- Add richer workflow templates or composite actions in `render.py`; currently
  it emits the minimal trigger/logging skeleton with an event-id `run-name`.
- Add idempotency/deduplication helpers keyed by `Event.id`; not implemented in
  this foundation.
- Next QOL items (plan/workflow drift check, deeper doctor checks, typed event
  schemas, simulator, receiver dedupe, opencode-ci integration) are tracked in
  `PLAN.md`.
