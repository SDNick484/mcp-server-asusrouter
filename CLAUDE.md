# CLAUDE.md

## What this is

`mcp-server-asusrouter`: an MCP server, read-only by default, for a stock ASUSWRT router and its AiMesh nodes. It
answers who is on the network and where they are attached, whether the mesh is healthy, what the WAN is doing, how the
radios are set, and whether firmware is current. Sibling of `mcp-server-webos`, `mcp-server-shieldtv`,
`mcp-server-harmony`, `mcp-server-onkyo` and `mcp-server-sofabaton`; match their conventions.

The contract is the design spec (`docs/specs/2026-12-02-asusrouter-mcp-design.md`) and the implementation plan
(`docs/plans/2026-12-02-asusrouter-mcp.md`, its Global Constraints and Review Focus). When this file and either
disagree, stop and ask; do not pick one.

Names: package `mcp-server-asusrouter`, module `asusrouter_mcp`, console script `mcp-server-asusrouter`, tool prefix
`asusrouter_`, env prefix `ASUSROUTER_`. Python `>=3.12` (CI runs 3.12, 3.13, 3.14). MIT, author "Nicholas E. Andrade".

## The gate

Run it from the repo root, in the project's virtualenv, before every commit and again before calling anything done:

```sh
.venv/bin/python -m ruff check . && .venv/bin/python -m ruff format --check . \
  && .venv/bin/python -m mypy src && .venv/bin/python -m pytest -q \
  && .venv/bin/python scripts/sync_shared.py --check
```

That is `ruff check`, `ruff format --check`, `mypy src` (strict), `pytest`, and `sync_shared.py --check`. CI runs the
same through its `test` and `shared-drift` jobs, plus a wheel smoke test (Linux, Windows) and an Alpine one.
A test skipped because a tool is missing is not a pass. Never skip or loosen a test to get green.

## Layout

- `src/asusrouter_mcp/config.py`: `Config` and `load_config`: env in, never raises, problems are variable names only,
  the password is kept out of `repr`
- `src/asusrouter_mcp/errors.py`: `RouterError` and its typed subclasses with stable codes; they are `ToolError`s so
  their one-line messages reach the model
- `src/asusrouter_mcp/allowlist.py`: `READ_ENDPOINTS`, `READ_HOOKS`, `READ_NVRAM_KEYS`, `SECRET_KEY`,
  `check_request`, `build_hook`
- `src/asusrouter_mcp/client.py`, `tls.py`: the router client (allowlisted reads, pinned TLS, re-login, back-off)
- `src/asusrouter_mcp/parse.py`, `derive.py`, `assumptions.py`: parsers (the library's readers), derived meaning,
  and the registry of unconfirmed router behaviour
- `src/asusrouter_mcp/cache.py`: `TtlCache` (single-flight per key, stale fallback on `RouterError`), `Freshness`
- `src/asusrouter_mcp/data.py`: `SOURCES` (one request and its parser each), `GROUP_SOURCES` and `TTL` (spec 5.4),
  `RouterData.fetch(group)`; `context.py`: `AppContext`, `make_context`, `require_data`
- `src/asusrouter_mcp/reads/`: one module per tool, each with `register(mcp, ctx)`; `common.py` holds `Envelope`,
  `envelope`, `tool_error`, and `run_read`
- `src/asusrouter_mcp/writes.py`, `confirm.py`: the write framework (spec 11): `WriteAction` templates, the
  `WriteAllowlist`, `WritingClient`, `run_write` (preview, confirm, one request, read-back), and the confirm tokens.
  Loaded only with `ASUSROUTER_ENABLE_WRITES=true`
- `src/asusrouter_mcp/write_tools/`: one module per write tool, each with `ACTIONS` and `register(mcp, ctx)`, listed by
  name in `MODULES`; `enabled(config)` is the flag gate. Its behaviour is tested in `tests/test_write_<module>.py` with
  the `write_rig` fixture (`tests/writedata.py`); `tests/writeprobe.py` is the worked example
- `src/asusrouter_mcp/server.py`: `build_server(config)`, registering the `reads` modules in a fixed order, then the
  enabled `write_tools`
  (`MCPServer` from `mcp` 2.x); the lifespan logs out of the router on shutdown
- `src/asusrouter_mcp/cli.py`: `serve` (default; stdio or `--http`), `doctor`, `sim [--profile ...]`
- `src/asusrouter_mcp/sim/`: the fake router and the fixture sets (`healthy`, `stale_node`) it serves;
  `standalone.py` runs it over TLS for `deploy/alpine/smoke-test.sh` (`SMOKE_ROUTER=sim`)
- `tests/contract/`: `assert_schema_snapshot(tool)` and each tool's `<tool>.schema.json` (`UPDATE_SNAPSHOTS=1`)
- `deploy/app.toml`, `deploy/release/`: continuous deployment through ha-deploy's release mode (its
  `docs/contract.md` is the format). `build.sh` builds one release unprivileged into `$HADEPLOY_OUT`
  (a `--copies` venv and `run.sh`); `rehearse.sh` (the CI `release` job) runs a real adopt, deploy, and
  rollback. The init script uses `/opt/mcp-server-asusrouter/current` when it exists. A release is built in
  one place and run from another, so nothing may start the server through `venv/bin/mcp-server-asusrouter`:
  use `python -m asusrouter_mcp`.
- **Shared with the siblings; the source of truth is mcp-server-shared.** `remote.py`, `logsafe.py`, `tasks.py`,
  `ratelimit.py`, `registry.py`, `lookup.py`, `tools.py`, `feedback.py`, `deploy/alpine/commit.sh`, the synced tests
  (`test_remote.py`, `test_authorization.py`, `test_logsafe.py`, `test_tasks.py`, `test_ratelimit.py`,
  `test_registry.py`, `test_lookup.py`, `test_feedback.py`, `test_tool_annotations.py`), `scripts/sync_shared.py` and
  `shared.lock`. Never hand-edit them here. Change them in mcp-server-shared, then run
  `python scripts/sync_shared.py --update` and commit the files together with `shared.lock`. `--check` (CI's
  `shared-drift` job) fails on any difference from the locked commit; the weekly scheduled run also fails once
  mcp-server-shared `main` has moved past it. If a task seems to need a change to a synced file, stop and report.
- `HARDWARE_VALIDATION.md` changes nothing on the router and has numbered steps; `HARDWARE_VALIDATION_WRITES.md` is the
  pass that does, with one step per write tool, named after it. Every assumption has its step in one of the two.
- `tests/`: async tests use anyio's pytest plugin (`pytest.mark.anyio`), not pytest-asyncio.
  `test_guardrails.py` holds the rules below that a scan can enforce.

## Rules for changes

- **Read-only by default.** Without `ASUSROUTER_ENABLE_WRITES=true` there is no write tool, no write method on the
  client, and `writes.py` is not imported; tools/list and the requests to the router are the six read tools' and nothing
  else. Only `writes.py` may name a write endpoint (`applyapp.cgi`, the one it uses) or the request fields `rc_service`
  and `action_mode`. No code in `src/` may name `apply.cgi`, `netool.cgi`, `set_ledg.cgi`, or `get_diag_`.
  `test_guardrails.py` enforces all of it. The owner released the writes in spec section 11 on 2026-12-29, and no
  others.
- **A write is a named action with a fixed template** (`WriteAction`: constant service and mode, constant fields, and
  parameters with a pattern each), declared as a constant in its tool's module and run through `run_write`. Never a
  generic nvram set, a service or field name taken from a caller, a second path to the router, or a retry of a write.
  Reboots need `ASUSROUTER_ENABLE_DISRUPTIVE=true` as well.
- **The allowlist is the only door.** The client builds a read only through `allowlist.check_request`: an endpoint
  in `READ_ENDPOINTS`, `appGet.cgi` hook functions in `READ_HOOKS`, `nvram_get` keys in `READ_NVRAM_KEYS`, hook
  arguments that are bare identifiers. Anything else raises `NotAllowed` before a socket is touched. Widen the
  allowlist deliberately, with a test and a spec reference in the same commit. What a write sends, and the nvram keys it
  reads its state from, are declared on its `WriteAction` instead, and never added to the read allowlist.
- **The deny pattern.** A key matching `allowlist.SECRET_KEY` (psk, passwd, password, `_key`, radius_key, secret,
  token, cookie, wpa_, serial_no, http_username) is never requested and is dropped from any parsed response before it
  reaches the cache. A Wi-Fi password, RADIUS key, or any other secret never appears in a response, a log line, a
  fixture, a preview, or an error. A confirm token never appears in a log line.
- **`parse.py` is the only importer of the `asusrouter` library.** Every `import asusrouter...` lives in
  `src/asusrouter_mcp/parse.py` and nowhere else. The library's connection object writes to the router and probes
  tool endpoints on its own, so it is never constructed; only its response readers are used. A guardrail test enforces
  the one-file rule.
- **Never, at any version:** firmware flash, factory reset, AiMesh rebuild or node removal, admin credential change.
  They have no code path, and a test checks their names appear nowhere in `src/`.
- **No live router outside the owner's hardware pass.** Never contact a real router from tests, scripts, CI, or by
  hand, and make no network call to any LAN address. Tests use the fake router and the sanitised fixtures. The only
  network access a worker needs is pip and the GitHub URLs `sync_shared.py` uses.
- **Never guess.** Where the router does not report something (backhaul type, node health), say it is unknown rather
  than inventing a value. Every unconfirmed router behaviour goes in the assumptions registry, cited where the code
  relies on it, with a step in `HARDWARE_VALIDATION.md` (`tests/test_assumptions.py` fails without one).
- Typed errors (`errors.py`) for anything the model or user can act on; other exceptions reach the model only as
  "Error executing tool". No response bodies, credentials, or tokens in any message or log.
- Log to **stderr only** (stdout is the stdio transport), through `logsafe`.
- Every tool has a `title`, explicit annotations (`READ_ONLY` for a read), a `@tier(...)` directly under `@mcp.tool`,
  and a TypedDict return type.
- HTTP defaults: bind `127.0.0.1`, port `8709`, path `/asusrouter/mcp`.
- Changes that users would notice get one bullet under `## [Unreleased]` in `CHANGELOG.md`, one line per bullet.
- Use test-driven development: a failing test first, then the code.

## Privacy: this repo is public

Placeholders only in anything tracked (code, comments, tests, fixtures, docs, commit messages, branch names, issues,
PRs): `192.0.2.1`, `router.example.com`, `node-1`, `AA:BB:CC:00:00:01`, WAN `203.0.113.x`, `mcp.example.com`. Never a
real LAN address, MAC, hostname, host ID, serial, SSID, Tailscale name, tunnel ID, or credential. Raw router captures
live outside the repo.

Before every commit, grep the staged diff for the 192.168 private range and expect no output (also for the owner's LAN
domain, from the owner's global rules, which must not be written into this repo):

```sh
git diff --cached | grep -nE '192\.168\.'
```

`test_guardrails.py` also scans tracked files for real LAN addresses. If you find an existing violation, stop and tell
the owner; do not rewrite history to fix it.

No en dashes or em dashes in the README, docs, CHANGELOG, comments, or PR text. Use the Oxford comma.

## Commits and branches

Commit as `Nick Andrade <SDNick484@users.noreply.github.com>`, with conventional messages (`feat:`, `fix:`, `test:`,
`docs:`, `ci:`, `chore:`), through the repo's commit hooks (never `--no-verify`). One branch and one PR per change,
CI green before calling it done. Never push to `main`, force-push, rewrite history, or merge a PR unless the owner asks
in that session. Planned work is tracked as GitHub issues titled `Prompt: ...`.

## Releases

Version lives only in `src/asusrouter_mcp/__init__.py` (`pyproject.toml` reads it). Bump it and add a CHANGELOG.md
section for every release: pip treats a same-version install as already satisfied. Pushing tag `vX.Y.Z` runs
`.github/workflows/release.yml` (PyPI trusted publishing, then a GitHub release). CONTRIBUTING.md has the steps and the
one-time PyPI setup.

## Commands

```sh
pip install -e ".[dev]"
mcp-server-asusrouter                          # serve over stdio (the default)
mcp-server-asusrouter serve --http             # HTTP on 127.0.0.1:8709/asusrouter/mcp
mcp-server-asusrouter doctor [--login]        # print the router's TLS fingerprint; --login also tests the credentials
mcp-server-asusrouter sim --profile stale_node # the server against a simulated router (fixtures, 127.0.0.1)
python scripts/sync_shared.py --check [--latest]   # shared files vs mcp-server-shared
python scripts/sync_shared.py --update             # take mcp-server-shared main
python scripts/smoke_stdio.py --expect-version X --call asusrouter_get_status -- mcp-server-asusrouter
```
