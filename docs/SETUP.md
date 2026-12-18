# Setup and requirements

This page lists every requirement for each way of using `repo-connect`, then
walks through local setup, VS Code notebooks, GitHub connection setup,
authentication, the live test pair, and troubleshooting.

## Requirement matrix

| Goal | Required | Optional / notes |
| --- | --- | --- |
| Use library/CLI locally | Nix with flakes **or** Python ≥ 3.11 | `git` to clone; no runtime third-party packages |
| Run tests/linters | Nix dev shell **or** `pip install -e ".[dev]"` | `pytest`, `ruff`, `mypy` |
| VS Code notebooks | Nix + flakes, VS Code, extensions below | `direnv` + nix-direnv (recommended); Jupyter is in the dev shell |
| Publish from a workflow | Manifest, token allowed to dispatch to every subscriber, `REPO_CONNECT_TOKEN` secret, Python ≥ 3.11 runner | `gh` CLI for manual runs; Nix runner alternative |
| Receive in a subscriber | Actions enabled; receiver workflow on the **default branch** | No token is needed on the subscriber side |
| GitHub Enterprise Server | `GITHUB_API_URL` or `--api-url` set to `https://<host>/api/v3` | Token permissions depend on your GHE instance |
| Live notebook cells | `REPO_CONNECT_LIVE=1` plus `REPO_CONNECT_TOKEN` or `GITHUB_TOKEN` | Token must dispatch to the test subscriber |
| Trigger test workflow | Secret `REPO_CONNECT_TOKEN` in `repo-connect-test-publisher` | `gh workflow run` or Actions UI |
| Operate the system | Network access to your GitHub API endpoint | No server, database, queue, or daemon |

Supported flake systems: `x86_64-linux`, `aarch64-linux`, `x86_64-darwin`,
`aarch64-darwin`. The package is pure Python and works anywhere Python ≥ 3.11
is available.

## 1. Local shell, CLI and library

### Nix (recommended)

Enable flakes (`experimental-features = nix-command flakes` in `nix.conf`), then:

```sh
nix develop                    # dev shell: Python, CLI, tests, linters, Jupyter
nix build                      # build the package and run its tests
nix run .# -- --help           # run the CLI from the flake
nix run .# -- validate --manifest examples/repo-connect.toml
```

The dev shell puts `src/` on `PYTHONPATH`, sets `REPO_CONNECT_ROOT`, and gives
you `repo-connect`/`python` from the flake environment. Nothing is installed
into the system Python.

### direnv + nix-direnv

The repository has `.envrc`:

```sh
direnv allow   # once per .envrc change
```

After that, entering the directory loads the dev shell automatically and the
shellHook creates `.direnv/python` for VS Code.

### Without Nix

Requirements: Python ≥ 3.11 and pip. Runtime has **no third-party dependencies**.

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"        # editable install plus pytest, ruff, mypy
repo-connect --version
pytest
```

To use it from another project without the checkout:

```sh
pip install "git+https://github.com/Cairnstew-Projects/repo-connect@main"
```

`repo-connect` and `python -m repo_connect` are equivalent entry points.

## 2. VS Code and notebooks

Requirements:

1. Nix with flakes and this repo loaded via `direnv allow` or `nix develop`.
2. VS Code with the extensions in `.vscode/extensions.json`:
   `ms-python.python`, `ms-toolsai.jupyter`, `mkhl.direnv`,
   `jnoortheen.nix-ide`.
3. The dev shell does the rest:
   - creates `.direnv/python` → the flake Python;
   - links `~/.local/share/jupyter/kernels/repo-connect` → the generated
     kernel spec;
   - puts `python`, `pytest`, `ruff`, `mypy`, `pip`, `ipykernel`,
     `ipywidgets`, `jupyterlab`, `notebook`, `nbformat`, `nbconvert`, and
     `nbclient` on `PATH`.

Steps:

1. Run `direnv allow` (or `nix develop`) in the repo.
2. Open the folder in VS Code; accept recommended extensions.
3. `.vscode/settings.json` already sets:
   - interpreter: `${workspaceFolder}/.direnv/python`;
   - notebook root: workspace folder;
   - extra analysis path: `src`;
   - pytest at `tests`.
4. Open `examples/repo_connect_smoke.ipynb` and pick the **repo-connect**
   kernel (displayed as `repo-connect (Python 3.14)`).
5. Run all cells. They are offline by default; live cells require
   `REPO_CONNECT_LIVE=1` and a token (see section 4 below).

Kernel wrapper details: the kernel uses an absolute interpreter path, clears
`_PYTHON_SYSCONFIGDATA_NAME`/`_PYTHON_HOST_PLATFORM` (leftovers that can break
`sysconfig` in editor-spawned kernels), and adds `$REPO_CONNECT_ROOT/src` to
`PYTHONPATH`, so source edits are picked up without reinstalling.

Browser UI / CLI execution:

```sh
nix develop -c jupyter lab examples/repo_connect_smoke.ipynb
nix develop -c jupyter nbconvert --to notebook --execute \
  examples/repo_connect_smoke.ipynb --stdout > /dev/null
```

Non-Nix notebook alternative: install `ipykernel`/`jupyterlab`, then
`python -m ipykernel install --user --name repo-connect --display-name
"repo-connect"` and select that kernel.

## 3. GitHub connection prerequisites

To create a working connection `publisher repo → subscriber repo` via
`repository_dispatch`, you need:

1. **Organization and manifest** — `org` (owner) and `[[topics]]` entries.
   A manifest is just a TOML file; each publisher workflow needs access to it
   (usually checked in beside the workflow, or in a central repo checked out
   alongside).
2. **Subscriber repository** — GitHub Actions enabled, and a receiver workflow
   committed to its **default branch** with the exact topic in
   `on: repository_dispatch: types: [<topic>]`.
3. **Publisher repository** — a workflow (or local script) that runs
   `repo-connect publish`. It needs the manifest, Python ≥ 3.11 (or Nix), and a
   token with permission to dispatch to every subscriber.
4. **Authentication** — a token stored as a secret (see section 4). No token or
   secret is needed on the subscriber side just to receive events.
5. **Network access** to the GitHub REST API (`https://api.github.com`, or your
   GitHub Enterprise endpoint).

### Receiver workflow (subscriber repo)

Render and commit the minimal workflow:

```sh
repo-connect render repo.released --manifest repo-connect.toml \
  > .github/workflows/on-repo-released.yml
```

It listens for `repository_dispatch` type `repo.released`, logs
`github.event.client_payload`, and starts with `permissions: contents: read`.
Generated workflows already set `run-name: "repo.released
${{ github.event.client_payload.id }}"` so Actions runs are traceable to the
event id; edit freely if you prefer another title. Add your handling steps after
the logging step. The event payload is available to steps as
`github.event.client_payload` and the topic as `github.event.action`.

Alternatively use the reusable receiver action, which validates the envelope and
exposes outputs:

```yaml
- id: event
  uses: Cairnstew-Projects/repo-connect/receiver@main
- run: echo "topic=${{ steps.event.outputs.topic }} id=${{ steps.event.outputs.event_id }}"
```

Outputs: `topic`, `event_id`, `source`, `sent_at`, `data` (JSON string). The test
subscriber workflow uses this receiver action live.

Before going live, run the read-only wiring check:

```sh
repo-connect doctor --manifest repo-connect.toml --live
# or JSON:
repo-connect doctor --manifest repo-connect.toml --live --json
```

`doctor` validates the manifest and rendering offline; `--live` additionally
checks each subscriber repository, its default branch, and that a workflow file
contains `repository_dispatch` plus the topic string (no dispatch is sent).

The workflow file must exist on the default branch before GitHub will run it.

### Publisher workflow (publisher repo)

The simplest publisher workflow is the reusable workflow from this repository
(pins should replace `@main` with a tag/SHA for production):

```yaml
jobs:
  publish:
    uses: Cairnstew-Projects/repo-connect/.github/workflows/publish.yml@main
    with:
      topic: repo.released
      manifest: repo-connect.toml
      payload: '{"version":"1.0.0"}'
    secrets:
      token: ${{ secrets.REPO_CONNECT_TOKEN }}
```

It checks out the caller repo/manifest, sets up Python, optionally mints an App
token (`app-id`/`owner` inputs + `app-private-key` secret), validates, publishes,
and exposes `event_id` through the composite action. You can also call
`uses: Cairnstew-Projects/repo-connect@main` directly after checkout/setup-python
with `topic`, `manifest`, `payload`, `source`, `token`, `api-url` inputs.

Example inline workflow using the checked-in manifest and Python (pin `@main`
to a tag/SHA in production):

```yaml
name: Publish repo.released

on:
  workflow_dispatch:
    inputs:
      payload:
        description: JSON object passed as event data
        required: false
        default: '{"version":"1.0.0"}'

permissions:
  contents: read

jobs:
  publish:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install repo-connect
        run: python -m pip install "git+https://github.com/Cairnstew-Projects/repo-connect@main"

      - name: Validate manifest and publish
        env:
          REPO_CONNECT_TOKEN: ${{ secrets.REPO_CONNECT_TOKEN }}
          GITHUB_REPOSITORY: ${{ github.repository }}
          PAYLOAD: ${{ inputs.payload }}
        run: |
          repo-connect validate --manifest repo-connect.toml
          repo-connect topics --manifest repo-connect.toml
          repo-connect publish repo.released \
            --manifest repo-connect.toml \
            --source "$GITHUB_REPOSITORY" \
            --payload "$PAYLOAD"
```

Nix runner alternative (once Nix is available on the runner):

```sh
nix run github:Cairnstew-Projects/repo-connect -- publish repo.released \
  --manifest repo-connect.toml --payload '{"version":"1.0.0"}'
```

Pass the payload through an environment variable or `@file`/stdin rather than
interpolating untrusted input into shell code. For dry runs locally:

```sh
repo-connect publish repo.released --manifest repo-connect.toml --dry-run \
  --payload '{"version":"1.0.0"}'
```

### Publishing from Python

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

### Parsing on the receiver

```python
from repo_connect import Event

event = Event.from_client_payload(
    payload,                    # github.event.client_payload as a dict
    action=github_event_action, # github.event.action; optional consistency check
)
```

## 4. Authentication and permissions

The dispatch endpoint (`POST /repos/{owner}/{repo}/dispatches`) requires write
access to repository contents on the **target** repository. Use one of:

| Credential | Permissions |
| --- | --- |
| Classic personal access token | `repo` scope (covers all target repos the account can access) |
| Fine-grained personal access token | `Contents: read and write` on every subscriber repo (plus repository metadata access) |
| GitHub App installation token | Repository permission `Contents: read and write` on every subscriber repo |

The automatic `GITHUB_TOKEN` in Actions is scoped to the workflow's own
repository and cannot dispatch to other repositories; do not rely on it for
cross-repo connections.

`org` is only the **default owner** for short subscriber names. A manifest can
list explicit `owner/repo` subscribers in other organizations or personal
accounts, and publishers are not restricted by `repo-connect`—any repo with a
credential can publish. Actual reach is bounded by the credential's repository
access (and, for fine-grained PATs/apps, org approval where applicable).

The notebook's live verification cell also reads Actions runs on the subscriber
(`GET /repos/{owner}/{repo}/actions/runs`), so a fine-grained PAT or GitHub App
token used for the notebook needs `Actions: read` in addition to dispatch
access. A classic PAT with `repo` scope already covers both. The publisher
workflow only dispatches, so it needs dispatch/`Contents: read and write` only.

Store the token as a repository, environment, or organization secret named
`REPO_CONNECT_TOKEN` in the publisher repository:

```sh
gh secret set REPO_CONNECT_TOKEN --repo Cairnstew-Projects/my-publisher
# or non-interactively: gh secret set ... --body "$(gh auth token)"
```

Do not commit tokens. Prefer a dedicated token/App with least privilege and
rotate it. CLI token lookup order: `--token`, `$REPO_CONNECT_TOKEN`, then
`$GITHUB_TOKEN`. For GitHub Enterprise set `$GITHUB_API_URL` or `--api-url`
(the transport posts to `<api-url>/repos/<owner>/<repo>/dispatches`).

### GitHub App for many repos (recommended)

A GitHub App removes the need to create or store a token **per repository
connection**:

1. Create an org-owned GitHub App with repository permission
   `Contents: read and write` (add `Actions: read` if notebook/workflow
   verification must read Actions runs). Install it on all (or selected)
   repositories in the org.
2. Store the App ID as an org variable and the private key as an org secret
   (for example `REPO_CONNECT_APP_ID` and `REPO_CONNECT_APP_PRIVATE_KEY`), or
   repository secrets where org secrets are not shared.
3. In a publisher workflow, mint a short-lived installation token and pass it to
   `repo-connect`:

```yaml
- uses: actions/create-github-app-token@v2
  id: app-token
  with:
    app-id: ${{ vars.REPO_CONNECT_APP_ID }}
    private-key: ${{ secrets.REPO_CONNECT_APP_PRIVATE_KEY }}
    owner: Cairnstew-Projects
    # omit `repositories` to scope to all repositories the installation covers

- env:
    REPO_CONNECT_TOKEN: ${{ steps.app-token.outputs.token }}
    GITHUB_REPOSITORY: ${{ github.repository }}
  run: |
    repo-connect publish repo.released --manifest repo-connect.toml \
      --payload '{"version":"1.2.3"}'
```

`repo-connect` currently accepts any bearer token or mints installation tokens
itself via optional GitHub App credentials:

```sh
repo-connect publish repo.released --manifest repo-connect.toml \
  --app-id "$REPO_CONNECT_APP_ID" \
  --app-private-key /path/to/app.private-key.pem \
  --payload '{"version":"1.2.3"}'
# or env: REPO_CONNECT_APP_ID, REPO_CONNECT_APP_PRIVATE_KEY (path or PEM),
# optional REPO_CONNECT_INSTALLATION_ID; static tokens take precedence
```

Local App JWT signing requires the `openssl` executable (RS256 via a temporary
0600 key file, cleaned up after signing). If no installation id is supplied, the
provider resolves it from `/orgs/<org>/installation` (falling back to
`/users/<owner>/installation`) using the manifest `org`. Installation tokens are
cached in memory until shortly before expiry. In Actions, `actions/create-github-app-token@v2`
can mint the token instead; both paths are supported. For many publishers,
template this into a reusable workflow
or composite action so each publisher repo only supplies topic/payload and the
manifest. Operational notes:

- One installation token can dispatch to every repo the installation covers;
  one request is still made per subscriber. Installation tokens expire after
  about an hour, so mint per run.
- Installation scope is the authorization boundary: if a publisher workflow can
  access the token, it can dispatch to any topic/repo covered by the
  installation. Use separate Apps/installations or permissions if you need
  tighter trust boundaries.
- `Contents: read and write` is broader than dispatch alone; keep the token out
  of untrusted steps and pin third-party actions. Classic PATs grant even broader
  access and require creating/managing credentials yourself.
- GitHub rate limits apply per token/installation; transport retries transient
  errors (429/5xx/network) with exponential backoff and `Retry-After`, while
  fan-out concurrency remains a future improvement.

## 5. Live test pair and notebook

The org has a dedicated safe test pair:

| Role | Repository | Files |
| --- | --- | --- |
| Publisher | `Cairnstew-Projects/repo-connect-test-publisher` | `repo-connect.toml`, `.github/workflows/publish-test.yml`, secret `REPO_CONNECT_TOKEN` |
| Subscriber | `Cairnstew-Projects/repo-connect-test-subscriber` | `.github/workflows/on-repo-connect-test.yml` |

Topic: `repo-connect.test`. The subscriber workflow verifies the envelope shape
and topic, writes the payload to the run summary, and puts the event id in the
run name (`repo-connect.test <event-id>`). The publisher workflow uses
`workflow_dispatch` input `payload` and runs `repo-connect` installed from this
repository's `main` branch.

Trigger an Action-to-Action test:

```sh
gh workflow run publish-test.yml \
  --repo Cairnstew-Projects/repo-connect-test-publisher \
  -f payload='{"from":"repo1-action"}'
```

Verify:

```sh
gh run list --repo Cairnstew-Projects/repo-connect-test-publisher --limit 3
gh run list --repo Cairnstew-Projects/repo-connect-test-subscriber --limit 3
gh run view <run-id> --repo Cairnstew-Projects/repo-connect-test-subscriber --log
```

Trigger a live test from the notebook:

```sh
export REPO_CONNECT_LIVE=1
export REPO_CONNECT_TOKEN="$(gh auth token)"   # or use GITHUB_TOKEN
nix develop -c jupyter lab examples/repo_connect_smoke.ipynb
```

Remote manifests from flags/env:

```sh
repo-connect validate --manifest-repo Cairnstew-Projects/repo-connect-test-publisher \
  --manifest-path repo-connect.toml --manifest-ref main
```

Verify a live publish end to end (`publish --wait` or standalone `verify`):

```sh
repo-connect publish repo-connect.test --manifest examples/test-repos.toml \
  --token "$REPO_CONNECT_TOKEN" --wait --wait-timeout 90
repo-connect verify repo-connect.test --manifest examples/test-repos.toml \
  --event-id <event-id> --token "$REPO_CONNECT_TOKEN"
```

## 6. Definition of done / verification checklist

- [ ] `nix develop -c pytest` passes (or `pytest` in a venv).
- [ ] `nix develop -c ruff check src tests` and `nix develop -c mypy src` pass.
- [ ] `nix build` succeeds (runs tests via `pytestCheckHook`).
- [ ] `repo-connect validate --manifest <manifest>` succeeds.
- [ ] Subscriber receiver workflow is on its default branch and listens for the
      exact topic.
- [ ] Publisher has `REPO_CONNECT_TOKEN` secret with access to every subscriber.
- [ ] `repo-connect publish ... --dry-run` shows the expected targets/envelope.
- [ ] A live publish succeeds and the subscriber run completes successfully.
- [ ] Offline notebook executes cleanly; live notebook cells (when enabled)
      find and verify the subscriber run by event id.

## 7. Troubleshooting

| Symptom | Likely cause / fix |
| --- | --- |
| `error: no GitHub token` (exit 2) | Set `REPO_CONNECT_TOKEN`, `GITHUB_TOKEN`, or `--token`. |
| `GitHub API returned 403` | Token lacks write access/scope on the target repo (`repo` scope classic, `Contents: read and write` fine-grained/App). |
| `GitHub API returned 404` | Wrong owner/repo name, token cannot access repo, or missing repo access. |
| Dispatch succeeds but subscriber workflow does not run | Workflow is not on the subscriber's default branch; wrong `event_type`/`topics` name; workflow YAML invalid or Actions disabled. |
| `repository_dispatch` runs fail verification | Check full envelope in run log (`id`, `topic`, `source`, `sent_at`, `data`); event must be created by `repo-connect`/matching envelope. |
| `unknown topic` error | Add the topic and subscribers to the manifest; names must match exactly. |
| Payload rejected as >64 KB or non-JSON | Keep user data JSON-serialisable and under 64 KB; envelope uses 5 top-level properties. |
| Jupyter kernel missing in VS Code | Run `direnv allow`/`nix develop` once; confirm `~/.local/share/jupyter/kernels/repo-connect` exists (`jupyter kernelspec list`); reload VS Code window; pick **repo-connect** kernel. |
| VS Code uses wrong Python | Select `${workspaceFolder}/.direnv/python`; ensure `.envrc` is allowed and `.direnv/python` symlink exists. |
| `direnv: error .envrc is blocked` | `direnv allow` in repo root. |
| Kernel errors importing `sysconfig`/modules | Kernel wrapper should be used (not raw python); re-enter dev shell to recreate kernel spec. |
| `RepoRef`/`ManifestError` validation errors | Repo refs are `repo` (inherits `org`) or `owner/repo`; topic names ≤100 chars, start/end alphanumeric, allowed `. _ : - /`. |
| Unexpected workflow from `GITHUB_TOKEN` dispatch | Built-in token is repo-scoped; replace with PAT or GitHub App token. |

