# repo-connect QOL and architecture plan

Scope: improve `repo-connect` only. `opencode-ci` is intentionally untouched;
integration ideas are recorded for a later, separate change.

Design principles:

- Keep the core stdlib-only (no runtime third-party deps); optional auth helpers
  must not violate that without an opt-in extra.
- One concept per module; GitHub HTTP lives behind adapters (`Transport`,
  reader/verifier), manifest parsing behind manifest sources.
- Keep `data` opaque JSON; domain-specific event schemas belong to consumers.
- Human diagnostics to stderr; machine output (`--json`) to stdout.
- Additive changes first; README/docs updated with each behaviour change.

Status legend: **DONE** = implemented in this tranche; **NEXT** = next tranche;
**LATER** = backlog.

## P0 — foundation and daily ergonomics

| # | Item | Status | Notes |
| --- | --- | --- | --- |
| 1 | `--json` machine output for CLI (`validate`, `topics`, `publish`, `doctor`) | DONE | Global `--json` flag; stable JSON shapes documented in `docs/API.md`. |
| 2 | Event id visibility + `--event-id` override | DONE | `publish` prints `event id: <id>` and accepts `--event-id`; dry-run/envelope keep the same id; JSON delivery includes the event object. |
| 3 | Default receiver `run-name` includes event id | DONE | Rendered workflows set `run-name: "<topic> ${{ github.event.client_payload.id }}"` so runs are traceable to an event. |
| 4 | `render --all` and `--output-dir` | DONE | Render every manifest topic; write `on-<slug>.yml` files or print separated YAML. |
| 5 | `doctor` command (offline + `--live`) | DONE | Offline checks manifest/routing/render; `--live` checks repo access, default branch, and receiver workflow trigger presence using a token; `--json` supported. |
| 6 | Reusable publisher Action/reusable workflow | DONE | Root `action.yml` composite action + `.github/workflows/publish.yml` (`workflow_call`): installs repo-connect, mints optional App token, validates/publishes, exposes `event_id` output. Tested live from the test publisher repo. |
| 7 | GitHub App token provider | DONE | `auth.py`: `TokenProvider`, `StaticTokenProvider`, `GitHubAppTokenProvider`, `make_app_jwt`; RS256 via openssl temp key, org/user installation discovery, cached token; CLI `--app-id/--app-private-key/--installation-id` + env. |
| 8 | Remote/central manifest | DONE | `Topology.from_github()` + CLI `--manifest-repo/--manifest-ref/--manifest-path` (contents API, token-aware). Tested live against test publisher manifest. |
| 9 | Scaffolding/editor schema | DONE | `repo-connect init [--force]` writes a starter manifest; `repo-connect schema [--output PATH]` prints/writes manifest JSON Schema (checked in at `schema/repo-connect.schema.json`). |

## P1 — verifiability and scale

| # | Item | Status | Notes |
| --- | --- | --- | --- |
| 10 | `publish --wait`/`verify` command | DONE | `verify.py` (`wait_for_run`, `verify_event`, `RunCheck`), CLI `verify TOPIC --event-id ID`, `publish --wait [--wait-timeout]`; matches subscriber run display title by event id, polls completion. Tested live. |
| 11 | `plan` / `route` / workflow drift check | DONE | `repo-connect route TOPIC` (human/JSON subscriber resolution) + `repo-connect check-workflows [--dir DIR] [--json]` local workflow drift check; `publish --dry-run` covers plan previews. |
| 12 | Retries/backoff, rate limits, bounded concurrency | DONE | `GitHubTransport` retries 429/500/502/503/504/network with exponential backoff + `Retry-After` (`--retries`); `publish(max_workers=N)` bounded thread pool preserves manifest order (`--max-workers`). |
| 13 | Receiver composite action/helper | DONE | `receiver/action.yml` validates envelope and exposes `topic`, `event_id`, `source`, `sent_at`, `data`; test subscriber uses it live. |
| 14 | Structured `publish` receipt/report files | DONE | `publish --report PATH` writes JSON receipt (`ok`, event, deliveries, verification); atomically shaped same as JSON output. |
| 15 | `doctor` deeper checks | DONE | Cross-org scope notice, local workflow drift check (`check-workflows`), App installation coverage check/skip, repo/default-branch/trigger checks; read-only. |

## P2 — ecosystem and future

| # | Item | Status | Notes |
| --- | --- | --- | --- |
| 16 | Typed/versioned event schemas (optional) | DONE | Optional inline `schema` JSON Schema table per topic; built-in `eventschema` validator subset (`type`, `required`, `properties`, `additionalProperties`, `items`, `enum`, `const`, `pattern`, lengths, min/max, `allOf`/`anyOf`/`oneOf`, local `$ref`); `publish`/dry-run/simulate reject invalid `data` with `EventSchemaError`. |
| 17 | Offline simulator/test harness | DONE | `simulate.py` + `repo-connect simulate TOPIC ...` over `RecordingTransport`, optional `--fail-repo` and `--workflows` drift check, human/JSON output; tested. |
| 18 | Receiver-side dedupe helpers | DONE | `dedupe.py`: `FileDedupeStore` JSON state, TTL expiry, atomic writes, `check_and_mark`; CLI `repo-connect dedupe EVENT_ID --state PATH [--ttl-seconds] [--check-only]`. |
| 19 | Webhook/other transport | DONE | `transports.py`: `RecordingTransport`, `WebhookTransport` (URL template, headers/token, 2xx handling), `OutboxTransport` (JSONL append); all implement `Transport`. |
| 20 | opencode-ci integration seam (separate repo change) | LATER | Event outbox in opencode-ci → repo-connect publish; event catalog in manifest. Not implemented here; opencode-ci intentionally untouched. |

## Acceptance criteria for this tranche

- `pytest`, `ruff check src tests`, `mypy src`, and `nix build` pass.
- `repo-connect validate/topics/publish/doctor --json` emit valid JSON on stdout;
  human diagnostics remain on stderr.
- `publish` dry-run and live output identify the event id; `--event-id` sets it.
- `render` output includes `run-name` with the event id; `render --all --output-dir`
  writes one workflow per topic using deterministic filenames.
- `doctor --live` fails clearly without a token, and with a token reports each
  subscriber repo/workflow check without dispatching any events.
- README/docs/API updated to match; no changes in `opencode-ci`.
