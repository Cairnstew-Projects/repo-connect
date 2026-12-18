# Examples

| File | Purpose |
| --- | --- |
| `repo-connect.toml` | Org-wide sample manifest for `Cairnstew-Projects` (topic routing examples) |
| `test-repos.toml` | Topology for the live test pair: `repo-connect.test` → `repo-connect-test-subscriber` |
| `repo_connect_smoke.ipynb` | Offline + opt-in live notebook testing `repo-connect-test-publisher` → `repo-connect-test-subscriber` |

## Smoke notebook

Select the **repo-connect** kernel from `nix develop`/direnv. Offline cells need
no token; live cells require:

```sh
export REPO_CONNECT_LIVE=1
export REPO_CONNECT_TOKEN="$(gh auth token)"   # or GITHUB_TOKEN
```

The live cells dispatch `repo-connect.test` from the test publisher to the test
subscriber, find the subscriber Actions run whose run-name contains the event
id, and assert its conclusion is `success`.

## Test pair repositories

- `Cairnstew-Projects/repo-connect-test-publisher`
  - `repo-connect.toml`: topic `repo-connect.test` → `repo-connect-test-subscriber`
  - `.github/workflows/publish-test.yml`: `workflow_dispatch` publisher; needs
    repository secret `REPO_CONNECT_TOKEN`
- `Cairnstew-Projects/repo-connect-test-subscriber`
  - `.github/workflows/on-repo-connect-test.yml`: `repository_dispatch` receiver;
    verifies envelope and writes run summary; run-name contains event id

Trigger the test-pair workflow:

```sh
gh workflow run publish-test.yml \
  --repo Cairnstew-Projects/repo-connect-test-publisher \
  -f payload='{"from":"repo1-action"}'
```

Check the runs:

```sh
gh run list --repo Cairnstew-Projects/repo-connect-test-publisher --limit 3
gh run list --repo Cairnstew-Projects/repo-connect-test-subscriber --limit 3
```
