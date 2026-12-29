# Changelog

## [Unreleased]

### Added

- Clients are still listed and counted on firmware whose `update_clients.asp` carries no client data: the server recognises that page and reads the same records from the `get_clientlist` hook instead, the one hook added to the read allowlist; nothing changes, and nothing more is requested, where the page has the data. `sim --profile hook_fallback` shows it, from a synthetic fixture (AR-016, unconfirmed on hardware; hardware step 24).
- The write framework, off by default: with `ASUSROUTER_ENABLE_WRITES=true` (and `ASUSROUTER_ENABLE_DISRUPTIVE=true` for reboots) write tools are registered, each one a named action with a fixed template that is previewed from a fresh read, confirmed with a single-use token good for two minutes, sent once, and read back. `HARDWARE_VALIDATION_WRITES.md` is the checklist for them (#14).
- `asusrouter_set_client_block` (writes on, tier `everyday`) blocks or unblocks one client's internet access by MAC through the router's parental control rules, leaving every other rule and every schedule as it was (AR-020, unconfirmed on hardware; its write step is in `HARDWARE_VALIDATION_WRITES.md`) (#15).
- `asusrouter_set_leds` (a write tool, only with `ASUSROUTER_ENABLE_WRITES=true`): turns the router's LEDs on or off after a preview and a confirmation, and reads the state back; whether it reaches the AiMesh nodes' LEDs is not known (AR-024, unconfirmed on hardware) (#17).
- `asusrouter_set_guest_network`, a write tool (off by default): switches an existing guest network on or off by its name, on firmware that keeps its networks as profiles (`sdn_rl`), and refuses any other firmware with nothing sent; the radios restart, so every Wi-Fi device drops for a moment (AR-022, unconfirmed on hardware; #16).
- `asusrouter_set_port_forward` (tier `costly`, only with writes enabled) adds or removes one port forwarding rule: it keeps every other rule byte for byte, takes only a host inside the LAN subnet, refuses an overlapping port and a list it cannot send back exactly, and never switches port forwarding on or off (AR-026, unconfirmed on hardware; #18).
- `asusrouter_reboot` restarts the router or one AiMesh node, named by its MAC, after a preview of what drops; it needs both `ASUSROUTER_ENABLE_WRITES=true` and `ASUSROUTER_ENABLE_DISRUPTIVE=true`, and its answer is always `unconfirmed`. An admitted Access service token may use it unless `MCP_AUTOMATION_TIERS=read` is set (AR-028 to AR-030, unconfirmed on hardware; #19).

### Fixed

- `asusrouter_get_status`, `asusrouter_get_topology`, and `asusrouter_list_clients` count online clients by one rule, the one the web UI's Network Map showed on hardware: the client's own record says online, and it is not an AiMesh node. `asusrouter_list_clients` no longer lists AiMesh nodes, and gives `online: null` (listed only when asked for all clients) to a device the router has no record of; topology gains `clients_on_no_listed_node`; status `clients` and topology `client_counts` are `null` when the client list cannot be parsed (#36).

### Changed

- The `asusrouter` library is now 2.0 (`>=2.0.2,<2.1`, was 1.21), which raises the minimum `aiohttp` to 3.14.1 and adds `xmltodict` as a dependency, so upgrade an existing install; the router status (devicemap) and client records it no longer reads are now read in this server, with the same results.
- The minimum `mcp` is now 2.4 (was 2.3), the release the tests run on, so an upgrade of an existing install moves to it. The minimum PyJWT is now 2.15 (was 2.10): older versions can raise a `RecursionError` in the key lookup of the Cloudflare Access check (GHSA-42vr-xj54-vc7v).

## [0.1.0] - 2026-12-22

### Added

- `asusrouter_get_wan` names the WAN unit's own `state`, `stop_reason` (the router's reason it is not connected), and `no_physical_link`, and `internet_up` (and the status tool's `wan_up`, through one shared rule) is `false` when the unit says it is down even if `link_internet` still says 2; registry entry AR-017, checked by hardware steps 18 and 19.
- `asusrouter_get_topology` decodes every `re_path` value the upstream library knows (ethernet 1, 16, 32, 64; 2.4 GHz 2; 5 GHz 4, 6, 8, 10; 6 GHz 128; `mlo` 512) and gains `backhaul_rssi_dbm`, `backhaul_link_rate_mbps`, and `backhaul_parent` per node, all null where the router does not report them (AR-015, unconfirmed on hardware; a `re_path` that contradicts the node's parent fields, or an ethernet `re_path` with a parent field set, now reads `unknown`).
- `scripts/sanitise_capture.py` replaces every client vendor string with a stable `Vendor N` placeholder (one per vendor across both fixture sets, and for a name that equals a vendor), the `healthy` and `stale_node` fixtures are regenerated, and `tests/test_fixtures_clean.py` fails on any vendor outside the placeholder set.
- First hardware pass (2026-12-04, ZenWiFi BT8 with one ZenWiFi BD5 node on a cable): AR-001, AR-003, AR-004, AR-012, and AR-013 are `hardware-verified`, AR-012 now states that client link rates are megabits per second seen from the node, and `HARDWARE_VALIDATION.md` records what each step saw, including client counts that differ between the three tools and the web UI.
- `HARDWARE_VALIDATION.md`: a read-only checklist with a step for every assumption, each saying what to compare with the router's web UI, what confirms or contradicts it, and how to record the result; deferred and physical steps are marked, and `tests/test_assumptions.py` fails if an id has no step.
- README: prerequisites, tested hardware, install, configuration table, the fingerprint and re-pin steps, stdio and HTTP behind Cloudflare Access, the six tools with real example output from `sim`, the safety model, known limits, and the table of unconfirmed behaviour; `docs/OUT_OF_SCOPE.md` lists what the server will never do and what it leaves out; `tests/test_assumptions.py` checks the README cites every registry id.
- Continuous deployment with [ha-deploy](https://github.com/SDNick484/ha-deploy)'s release mode: `deploy/app.toml` (the manifest), `deploy/release/build.sh` (an unprivileged build of one release), and a CI `release` job (`deploy/release/rehearse.sh`) that runs a real adopt, deploy, and rollback in an Alpine container. `python -m asusrouter_mcp` now runs the command line.
- CI `audit` job: pip-audit scans the runtime dependencies for known vulnerabilities on every push, PR, and weekly run.
- `deploy/docker/`: an optional non-root container (`Dockerfile`, `.dockerignore`), and a CI `docker` job that builds it and checks it serves (`smoke-test.sh`).
- Scaffold: package `mcp-server-asusrouter` (module `asusrouter_mcp`), Python 3.12 to 3.14, MIT, with a placeholder `asusrouter_get_status` tool that answers `not_configured` and names the missing `ASUSROUTER_*` variables.
- `config.load_config`: reads the `ASUSROUTER_*` variables and the shared `MCP_HTTP_*` ones, never raises, reports missing or malformed values by variable name only, normalises the TLS pin, and keeps the password out of `repr`.
- Typed errors with stable codes (`not_configured`, `unreachable`, `tls_mismatch`, `credentials_refused`, `locked_out`, `captcha_required`, `reset_required`, `parse_failed`, `backing_off`, `not_allowed`).
- The read allowlist (`allowlist.py`): permitted endpoints, `appGet.cgi` hook functions and nvram keys, the secret deny pattern, and `check_request` and `build_hook`, which refuse anything else before a socket is touched.
- CLI: `serve` (default; stdio, or HTTP with `--http` or `--transport http`, bound to 127.0.0.1:8709 at `/asusrouter/mcp` by default), plus `doctor` and `sim`.
- Guardrail tests: only `parse.py` may import the `asusrouter` library; no code in `src/` names a write endpoint or a never-ever action; tracked files carry no real LAN address.
- Shared modules and tests synced from mcp-server-shared (`remote.py`, `logsafe.py`, `tasks.py`, `ratelimit.py`, `registry.py`, `lookup.py`, `tools.py`, `feedback.py`, `deploy/alpine/commit.sh`) with `scripts/sync_shared.py` and `shared.lock`.
- `scripts/smoke_stdio.py`: launches an installed server over stdio as an MCP client does and checks the first exchange.
- CI: tests on Python 3.12, 3.13, and 3.14, a wheel smoke test on Linux, macOS, and Windows, an Alpine (musl) smoke test, and the `shared-drift` check; a release workflow for PyPI trusted publishing; Dependabot for pip and GitHub Actions.
- Issue templates: a bug report and a hardware report.
- Alpine deployment: `deploy/alpine/` (`install.sh` that never overwrites the env file or data, `run.sh`, a supervise-daemon OpenRC script, `env.example`, `smoke-test.sh`), a cloudflared ingress example, and CI steps that shellcheck them and install, upgrade, start, and query the service in a bare `alpine:3`.
- Sanitised fixture sets `healthy` and `stale_node` (a ZenWiFi BT8 router with one BD5 node, healthy and stuck offline), made by `scripts/sanitise_capture.py`, which maps every MAC, address, name, SSID, alias, and hostname to a placeholder and refuses to write if anything original is left.
- `parse.py`: the library's endpoint readers for onboarding, client records, port status, firmware state, devicemap, and `appGet.cgi` hooks, returning plain dicts with every secret-shaped key dropped and failures reported by endpoint only.
- `derive.py`: band from `nband` and from connection keys, client name and its source, guest flag from `isGN`, backhaul from `re_path`, and node state (`online`, `stale`, `offline`) with its evidence.
- `assumptions.py`: the registry of unconfirmed router behaviour.
- Router client (`client.py`): allowlisted reads only, HTTPS pinned to the certificate's SHA-256 with no HTTP fallback (`tls.py`), one shared re-login when a session expires (JSON error or HTML login page), back-off from 30 s to 15 minutes, a permanent stop on refused credentials, captcha, or reset, lockout waits, at most 6 logins an hour, a fake router for tests (`sim/fake_router.py`), and `mcp-server-asusrouter doctor [--login]`, which prints the router's certificate fingerprint without sending credentials.
- Data layer: a per-source TTL cache (single-flight, last good data served marked `stale` with its age and reason when the router cannot be read), the six data groups with the spec's TTLs, and `mcp-server-asusrouter sim [--profile healthy|stale_node]`, which runs the server against a simulated router serving the sanitised fixtures on 127.0.0.1; CI's Alpine job also runs the installed service against a simulated router pinned over TLS.
- `asusrouter_get_topology`: the router and each AiMesh node with its state (`online`, `stale`, or `offline`) and the evidence, backhaul, ports, and client counts.
- `asusrouter_get_wan`: WAN link and internet state, connection type, WAN unit in use, and uptime; the IP, gateway, and DNS appear only with `ASUSROUTER_SHOW_WAN_ADDRESSES=true`.
- `asusrouter_get_firmware`: per node (router first), the model, current version, whether an update is available (null when the router does not say, as for an offline node), and the newer version when there is one, plus the router's last check state; it never asks the router to check.
- `asusrouter_list_clients`: who is on the network and where they are attached, with the name and where it came from, node, band, guest flag, signal, and time connected, filtered by node, connection, online state, or a text query.
- `asusrouter_get_wifi`: per radio the band (from `nband`), interface, enabled, SSID, hidden, channel, width, security mode, and client count, plus the guest networks with LAN access and expiry; a radio the router does not name a band for is left out, and no key or password is ever returned.
- `asusrouter_get_status`: router model, firmware, uptime, CPU and RAM use, WAN state, AiMesh node counts by state, client counts, and warnings (stale or offline node, firmware update, WAN down, insecure HTTP, stale data); without configuration it still answers `not_configured` and names the missing variables.

### Changed

- CI's `wheel-smoke` job no longer runs on macOS: its hosted runners are so often unavailable that the job sits queued and holds up the PR. It now runs on Linux and Windows only.
- The tests' output schema snapshots leave out titles, which the MCP SDK stopped listing in 2.4.0, so the suite passes on both 2.3 and 2.4. Nothing in a payload changed.
- The Alpine service starts the server with `python -m asusrouter_mcp` from the venv beside `run.sh`, and its OpenRC script uses `/opt/mcp-server-asusrouter/current` when it exists (release mode). A plain `install.sh` install behaves as before.
