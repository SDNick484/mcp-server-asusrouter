# mcp-server-asusrouter v1 Implementation Plan

> **For agentic workers:** each task below becomes one `Prompt:` issue worked by the issue-queue skill, one PR per task. Inside a task use superpowers:test-driven-development. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a read-only MCP server for a stock ASUSWRT router and its AiMesh nodes, with six tools, a client that cannot write, pinned TLS, and stable typed payloads.

**Architecture:** our own small aiohttp client talks to the router through a read allowlist; the `asusrouter` library is used only to parse responses. A per-group TTL cache sits between the client and six read modules, each of which owns one tool and its TypedDict payload. A fake router serves sanitised fixtures for tests and a `sim` mode.

**Tech Stack:** Python 3.12 to 3.14, `mcp>=2.3,<3` (`MCPServer`), `asusrouter>=2.0.2,<2.1` (readers only), `aiohttp`, `pytest` + `anyio`, ruff, mypy, setuptools.

**Spec:** `docs/specs/2026-12-02-asusrouter-mcp-design.md`. Read it with this plan; section numbers below refer to it.

**Reference sibling:** `SDNick484/mcp-server-webos`. "As webos" below means copy that repo's file or pattern and adapt names.

## Global Constraints

- Package `mcp-server-asusrouter`, module `asusrouter_mcp`, console script `mcp-server-asusrouter`, tool prefix `asusrouter_`, env prefix `ASUSROUTER_`.
- `requires-python = ">=3.12"`; CI matrix `["3.12", "3.13", "3.14"]`.
- Dependencies: `mcp>=2.3,<3`, `asusrouter>=2.0.2,<2.1`, `aiohttp>=3.14.1,<4`, `xmltodict>=1.0.4`, `typing_extensions>=4.7`, `pyjwt[crypto]>=2.10`, `uvicorn>=0.31`. Dev: `pytest>=8`, `anyio>=4`, `ruff>=0.6`, `mypy>=1.11`, `httpx2`.
- ruff `select = ["E","W","F","I","UP","B","SIM"]`, `line-length = 120`; `mypy --strict` clean on `src/`.
- MIT license; author "Nicholas E. Andrade"; commits as `Nick Andrade <SDNick484@users.noreply.github.com>`.
- Every `import asusrouter...` lives in `src/asusrouter_mcp/parse.py` and nowhere else (a test enforces it).
- No write path: no code in `src/` may name `apply.cgi`, `applyapp.cgi`, `netool.cgi`, `set_ledg.cgi`, or `get_diag_` (a test enforces it in v1).
- Placeholders only in tracked files: `192.0.2.1`, `router.example.com`, `node-1`, `AA:BB:CC:00:00:01`, WAN `203.0.113.x`. Never a real LAN address, MAC, hostname, host ID, or credential. Grep the staged diff for `192.168.` before each commit.
- No dashes (en or em) in README, docs, issues, or PR text; Oxford comma.
- Never contact a real router from tests, CI, or a worker. The only live contact is the owner's hardware pass.
- Shared modules arrive only via `scripts/sync_shared.py`; never hand-edit them.
- HTTP defaults: bind `127.0.0.1`, port `8709`, path `/asusrouter/mcp`.

## Review Focus

1. Token silently expired and the router answers 200 with an HTML login page instead of JSON: must count as expiry (one re-login), never `parse_failed`. Test in Task 2.
2. Several tool calls arrive while the session is expired: exactly one login happens, the others wait for it. Test in Task 2.
3. A client attached to a node MAC that is not in `get_cfg_clientlist` (node just removed or mid-rejoin): row has `node_label: null`, no crash. Test in Task 6.
4. A router with fewer radios (`wl3_nband` empty, or only two radios): radio omitted, no crash, band never guessed from the interface index. Test in Task 9.
5. A client record with no name fields at all, or `name` equal to `vendor`: name falls through to vendor, then MAC, with the right `name_source`. Test in Task 3.

---

## File map

```
pyproject.toml  LICENSE  CLAUDE.md  CHANGELOG.md  CONTRIBUTING.md  README.md  HARDWARE_VALIDATION.md  shared.lock
.github/workflows/{ci.yml,release.yml}  .github/dependabot.yml  .github/ISSUE_TEMPLATE/*
scripts/sync_shared.py  scripts/sanitise_capture.py  scripts/smoke_stdio.py
deploy/alpine/{install.sh,run.sh,mcp-server-asusrouter.initd,env.example,smoke-test.sh,commit.sh}
deploy/cloudflared/ingress.example.yml
src/asusrouter_mcp/
  __init__.py cli.py config.py errors.py allowlist.py            (Task 1)
  tls.py client.py doctor.py sim/fake_router.py                   (Task 2)
  parse.py derive.py assumptions.py sim/fixtures/{healthy,stale_node}/*   (Task 3)
  cache.py data.py context.py server.py reads/__init__.py reads/common.py  (Task 4)
  reads/{status,clients,topology,wan,wifi,firmware}.py            (Tasks 5 to 10)
  remote.py logsafe.py tasks.py ratelimit.py registry.py lookup.py tools.py feedback.py   (synced, Task 1)
tests/ mirrors the modules; tests/contract/*.schema.json (Task 4 on)
```

## Lanes

| Lane | Tasks | Runs after |
|---|---|---|
| 0 | 1 Scaffold | nothing |
| 1 | 2 Client, 3 Fixtures and parsing, 11 Deploy files | Task 1 (parallel, disjoint files) |
| 2 | 4 Data layer and server wiring | Tasks 2 and 3 |
| 3 | 5 to 10, one tool each | Task 4 (parallel, one module each) |
| 4 | 12 README, then 13 Hardware checklist | Tasks 5 to 10 |
| v2 | H1, then H2 to H6, v2 writes | v1 hardware pass and the owner's go (given 2026-12-29) |

---

### Task 1: Scaffold

**Files:**
- Create: `pyproject.toml`, `LICENSE`, `CLAUDE.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, `.gitignore`, `.github/workflows/ci.yml`, `.github/workflows/release.yml`, `.github/dependabot.yml`, `.github/ISSUE_TEMPLATE/{bug_report.yml,config.yml,hardware_report.yml}`, `scripts/sync_shared.py`, `scripts/smoke_stdio.py`, `shared.lock`, synced shared modules and tests, `src/asusrouter_mcp/{__init__.py,cli.py,config.py,errors.py,allowlist.py,server.py}`
- Test: `tests/test_config.py`, `tests/test_errors.py`, `tests/test_allowlist.py`, `tests/test_cli.py`, `tests/test_guardrails.py`

**Interfaces (Produces):**
- `config.Config` (frozen dataclass): `host: str | None`, `username: str | None`, `password: str | None` (excluded from `repr`), `port: int = 8443`, `tls_sha256: str | None` (normalised: lowercase hex, no colons), `allow_insecure_http: bool = False`, `show_wan_addresses: bool = False`, `system_label: str = "default"`, `http_bind: str = "127.0.0.1"`, `http_port: int = 8709`, `http_path: str = "/asusrouter/mcp"`, `problems: tuple[str, ...]`.
- `config.load_config(env: Mapping[str, str] | None = None) -> Config`: never raises; problems (missing `ASUSROUTER_HOST`, `ASUSROUTER_USERNAME`, `ASUSROUTER_PASSWORD`, or `ASUSROUTER_TLS_SHA256` when HTTPS) go to `problems` as variable names, never values.
- `errors.RouterError(Exception)` with class attribute `code: str` and `detail: dict[str, object]`; subclasses and codes: `NotConfigured("not_configured", missing)`, `Unreachable("unreachable")`, `TlsMismatch("tls_mismatch", presented_sha256)`, `CredentialsRefused("credentials_refused")`, `LockedOut("locked_out", seconds)`, `CaptchaRequired("captcha_required")`, `ResetRequired("reset_required")`, `ParseFailed("parse_failed", endpoint)`, `BackingOff("backing_off", seconds)`, `NotAllowed("not_allowed", endpoint)`.
- `allowlist.READ_ENDPOINTS: frozenset[str]` = `{"login.cgi","Logout.asp","ajax_onboarding.asp","update_clients.asp","get_port_status.cgi","detect_firmware.asp","ajax_status.xml","appGet.cgi"}`; `READ_HOOKS = {"nvram_get","cpu_usage","memory_usage","netdev","get_wan_unit","get_clientlist"}` (the last with no argument, spec 5.2); `READ_NVRAM_KEYS: frozenset[str]` (spec 5.2; WAN keys from the library's WAN map, radio keys for `wl0..wl3` and `wl{0..3}.{1..3}`, identity keys, `wl_ifnames`); `SECRET_KEY: re.Pattern[str]` = the spec 5.2 deny pattern; `check_request(endpoint: str, hook_calls: Sequence[tuple[str, str]] = ()) -> None` raising `NotAllowed`; `build_hook(calls: Sequence[tuple[str, str]]) -> str` returning `"hook=fn(arg);fn(arg)"` after `check_request`.
- `server.build_server(config: Config) -> MCPServer` with one placeholder tool `asusrouter_get_status` that returns `not_configured` with `problems` or `{"status": "not_implemented"}`.
- `cli.main(argv: list[str] | None = None) -> int`: subcommands `serve` (default; `--transport stdio|http`), `doctor`, `sim` (the last two print "not implemented yet" and return 2 until Tasks 2 and 4).

- [ ] **Step 1: Write failing tests**

```python
def test_missing_required_vars_listed_not_raised():
    c = load_config({})
    assert set(c.problems) >= {"ASUSROUTER_HOST", "ASUSROUTER_USERNAME", "ASUSROUTER_PASSWORD", "ASUSROUTER_TLS_SHA256"}

def test_pin_normalised():
    c = load_config({**BASE, "ASUSROUTER_TLS_SHA256": "4C:43:6D" + ":00" * 29})
    assert c.tls_sha256 == "4c436d" + "00" * 29

def test_insecure_http_drops_pin_requirement():
    c = load_config({**BASE_NO_PIN, "ASUSROUTER_ALLOW_INSECURE_HTTP": "true"})
    assert "ASUSROUTER_TLS_SHA256" not in c.problems

def test_password_never_in_repr():
    assert "s3cret" not in repr(load_config({**BASE, "ASUSROUTER_PASSWORD": "s3cret"}))

def test_http_defaults():
    c = load_config(BASE)
    assert (c.http_bind, c.http_port, c.http_path) == ("127.0.0.1", 8709, "/asusrouter/mcp")

def test_hook_outside_allowlist_refused():
    with pytest.raises(NotAllowed):
        build_hook([("netool", "")])

def test_no_allowlisted_key_is_secret_shaped():
    assert not [k for k in READ_NVRAM_KEYS if SECRET_KEY.search(k)]

@pytest.mark.parametrize("key", ["wl0_wpa_psk", "wl1_radius_key", "wl0_key", "http_passwd", "serial_no", "wan0_pppoe_passwd"])
def test_secret_pattern_catches(key):
    assert SECRET_KEY.search(key)

def test_only_parse_imports_asusrouter():   # tests/test_guardrails.py, scans src/ with ast
    assert offenders_importing("asusrouter", allow={"parse.py"}) == []

def test_no_write_endpoint_named_in_src():
    assert grep_src(r"apply\.cgi|applyapp\.cgi|netool\.cgi|set_ledg\.cgi|get_diag_") == []
```

- [ ] **Step 2: Run** `pytest -q`. Expected: failures for missing modules.
- [ ] **Step 3: Implement** the modules above, plus `pyproject.toml` (Global Constraints), CI as webos (`ci.yml`: test matrix, wheel-smoke on Linux, macOS, Windows over stdio with no config expecting `asusrouter_get_status` to answer with the missing variables, Alpine smoke, `shared-drift` via `SDNick484/mcp-server-shared/.github/workflows/shared-drift.yml` pinned by SHA; least-privilege `permissions`, SHA-pinned actions, `timeout-minutes`, `concurrency`), `dependabot.yml` (pip and github-actions, weekly), `release.yml` as webos (not run). Run `python scripts/sync_shared.py --update` to fetch all shared modules (no `exclude`). `CLAUDE.md` as webos's shape, stating the gate: read-only v1, the allowlist, the parse.py-only import rule, the never-ever actions, no live router outside the owner's hardware pass, and the privacy rules.
- [ ] **Step 4: Verify** `ruff check . && ruff format --check . && mypy src && pytest -q` all pass; `python -m build && pip install dist/*.whl && python scripts/smoke_stdio.py` prints the missing-variable answer.
- [ ] **Step 5: Commit** and open the PR.

Done when: CI green on all jobs including `shared-drift`.

---

### Task 2: Router client, TLS, back-off, fake router, doctor

**Files:**
- Create: `src/asusrouter_mcp/{tls.py,client.py,doctor.py}`, `src/asusrouter_mcp/sim/__init__.py`, `src/asusrouter_mcp/sim/fake_router.py`
- Modify: `src/asusrouter_mcp/cli.py` (wire `doctor`)
- Test: `tests/test_client.py`, `tests/test_tls.py`, `tests/test_doctor.py`, `tests/conftest.py` (fake router fixture, fake clock)

**Interfaces:**
- Consumes: `Config`, `errors.*`, `allowlist.check_request`, `allowlist.build_hook`.
- Produces:
  - `tls.make_session(config: Config) -> aiohttp.ClientSession`: `TCPConnector(ssl=aiohttp.Fingerprint(bytes.fromhex(config.tls_sha256)))` for HTTPS; plain connector only when `allow_insecure_http`.
  - `tls.async_fetch_fingerprint(host: str, port: int, timeout: float = 5.0) -> str`: lowercase hex SHA-256 of the leaf cert; sends no HTTP request and no credentials.
  - `client.RouterClient(config: Config, *, session_factory: Callable[[Config], aiohttp.ClientSession] = make_session, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep)`.
  - `async RouterClient.read(endpoint: str, params: Mapping[str, str] | None = None) -> str` and `async RouterClient.read_hook(calls: Sequence[tuple[str, str]]) -> str`: return the response body text; raise `RouterError` subclasses only.
  - `async RouterClient.close() -> None`: `Logout.asp` if logged in, then close the session.
  - `RouterClient.state -> ClientState` (frozen dataclass: `logged_in: bool`, `backing_off_until: float | None`, `stopped: str | None` holding an error code).
  - `sim.fake_router.FakeRouter`: aiohttp `web.Application` factory with knobs `username`, `password`, `responses: dict[str, str]` (endpoint or `appGet.cgi` hook key to body), `fail_login_with: int | None`, `lock_seconds: int`, `expire_token_after: int | None` (requests), `expired_mode: Literal["json","html"]`; records every request (`requests: list[tuple[str, str]]`).
  - `doctor.async_run_doctor(config: Config, *, check_login: bool, out: TextIO) -> int`: prints the fingerprint, compares with the pin, optionally logs in and out; exit 0 only when all checks pass.

Login exchange (match the library, spec 5.2): `POST login.cgi` with body `login_authorization=<base64 "user:pass">` and header `user-agent: asusrouter--DUTUtil-`; success is JSON with `asus_token`, sent afterwards as `cookie: asus_token=<token>` with the same user-agent. Reads use the HTTP method the library uses for that endpoint (mirror `asusrouter.modules.endpoint.get_endpoint_request_type` as a constant in `client.py` and assert equality in a parse-side compat test in Task 3). Error mapping from JSON `error_status`: 2 and 8 expired, 3 `CredentialsRefused`, 7 `LockedOut(remaining_lock_time)`, 10 `CaptchaRequired`, 11 `ResetRequired`. An HTML body where JSON was expected on an authenticated read means expired. Back-off and stop rules: spec 5.4 exactly (30 s doubling to 900 s, jitter, permanent stop on 3, 10, 11, lockout waits `remaining_lock_time`), plus a shared `ratelimit` bucket of 6 logins per hour.

- [ ] **Step 1: Write failing tests** (fake router and fake clock; no real sockets beyond localhost)

```python
async def test_login_then_read_sends_token_cookie(fake): ...  # fake.requests shows login.cgi then appGet.cgi with cookie
async def test_refuses_non_allowlisted_endpoint_before_any_request(client, fake):
    with pytest.raises(NotAllowed): await client.read("apply.cgi")
    assert fake.requests == []
async def test_json_expiry_relogs_once_and_retries(fake): ...   # error_status 2 -> exactly 2 logins total, data returned
async def test_html_expiry_relogs_once_and_retries(fake): ...   # Review Focus 1
async def test_concurrent_reads_during_expiry_share_one_login(fake): ...   # 5 gathered reads -> 1 extra login (Review Focus 2)
async def test_bad_credentials_stops_for_good(fake):
    fake.fail_login_with = 3
    with pytest.raises(CredentialsRefused): await client.read_hook([("nvram_get", "productid")])
    with pytest.raises(CredentialsRefused): await client.read_hook([("nvram_get", "productid")])
    assert fake.login_count == 1
async def test_lockout_waits_remaining_time(fake, clock): ...   # LockedOut(seconds=120); no login before clock +120
async def test_backoff_schedule(fake, clock): ...   # unreachable: attempts at +0, ~30, ~90, ~210 ... capped at 900 between attempts
async def test_login_rate_cap(fake, clock): ...    # 7th login inside an hour raises BackingOff
async def test_close_logs_out(fake): ...
async def test_wrong_pin_fails_in_handshake(tls_server): ...    # local self-signed server; TlsMismatch carries presented_sha256
async def test_right_pin_connects(tls_server): ...
async def test_no_http_fallback(tls_server_http_only): ...      # HTTPS config against HTTP-only server -> Unreachable, no plain request
async def test_doctor_prints_fingerprint_without_credentials(tls_server): ...  # server saw no login.cgi
```

- [ ] **Step 2: Run** `pytest tests/test_client.py tests/test_tls.py tests/test_doctor.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the interfaces above. Single-flight the login with an `asyncio.Lock`. Logs: endpoint, status, duration, error code; never bodies, tokens, or credentials (shared `logsafe`).
- [ ] **Step 4: Verify** full suite, ruff, mypy pass.
- [ ] **Step 5: Commit** and open the PR.

Done when: CI green; `mcp-server-asusrouter doctor` works against the fake router.

---

### Task 3: Fixtures, parsing, derivation, assumptions

**Files:**
- Create: `scripts/sanitise_capture.py`, `src/asusrouter_mcp/sim/fixtures/{healthy,stale_node}/{onboarding.txt,update_clients.txt,port_status.json,firmware.txt,devicemap.xml,hook_main.json,hook_identity.json,hook_wan.json,hook_wlan.json}`, `src/asusrouter_mcp/{parse.py,derive.py,assumptions.py}`
- Test: `tests/test_fixtures_clean.py`, `tests/test_parse.py`, `tests/test_derive.py`, `tests/test_assumptions.py`, `tests/test_compat.py`

**Needs the owner:** review the committed fixtures in the PR (they are derived from the owner's network).

**Interfaces:**
- Consumes: `allowlist.SECRET_KEY`, `allowlist.READ_NVRAM_KEYS`, `errors.ParseFailed`.
- Produces:
  - `scripts/sanitise_capture.py SRC_DIR DST_DIR`: reads the raw captures (outside the repo, given on the command line; the builder runs it locally from `~/.local/share/mcp-server-asusrouter-captures/<set>`), writes the nine fixture files per set. Maps MACs to `AA:BB:CC:00:00:NN` consistently across both sets and all files (router first, then node, then clients in sorted order), LAN IPs to `192.0.2.N`, WAN IP, gateway, and DNS to `203.0.113.N`, names, nicknames, SSIDs, node aliases, and hostnames to placeholders (`client-N`, `ssid-N`, `node-1`), drops every key matching `SECRET_KEY` and `serial_no`. Hook fixtures keep only keys in `READ_NVRAM_KEYS` (merging the library-era captures and `appGet.cgi__hook=topup_nvram.txt`). Prints counts only.
  - `parse.parse_onboarding(text: str) -> dict[str, Any]` with keys `nodes` (list of node dicts from `get_cfg_clientlist`), `attached` (`get_allclientlist`: node MAC -> connection key -> list of client MACs), `wired`, `wireless`.
  - `parse.parse_update_clients(text: str) -> dict[str, dict[str, Any]]`: uppercase MAC -> raw record from `fromNetworkmapd[0]`, non-MAC keys dropped.
  - `parse.parse_port_status(text: str) -> dict[str, dict[str, dict[str, Any]]]`: node MAC -> port id -> fields.
  - `parse.parse_firmware(text: str) -> dict[str, Any]`, `parse.parse_devicemap(text: str) -> dict[str, Any]`, `parse.parse_hook(text: str) -> dict[str, Any]`.
  - Every parser: library reader via `asusrouter.modules.endpoint.get_endpoint_reader` (a local reader in `parse.py` for `update_clients.asp` and `ajax_status.xml`, spec 5.3), then `strip_secrets`; any exception becomes `ParseFailed(endpoint)` with no body in the message.
  - `parse.strip_secrets(obj: T) -> T`: recursive, drops keys matching `SECRET_KEY`.
  - `parse.LIBRARY_REQUEST_TYPES: Mapping[str, str]` (from `get_endpoint_request_type`) for Task 2's compat test.
  - `derive.Band = Literal["2.4GHz","5GHz","6GHz"]`; `band_from_nband(value: str) -> Band | None` (`"2"` 2.4, `"1"` 5, `"4"` 6, else None; AR-003); `band_from_connection_key(key: str) -> Band | None` (`2G_*`, `5G_*`, `6G_*`; `wired_mac` None).
  - `derive.NameSource = Literal["nickname","dhcp","vendor","mac"]`; `name_and_source(record: Mapping[str, Any], mac: str) -> tuple[str, NameSource]` (spec 6 precedence).
  - `derive.is_guest(record: Mapping[str, Any]) -> bool`: `isGN == "1"` (AR-004).
  - `derive.Backhaul = Literal["ethernet","2.4GHz","5GHz","6GHz","unknown"]`; `decode_backhaul(node: Mapping[str, Any]) -> tuple[Backhaul, str]` returning the raw `re_path` too (AR-001).
  - `derive.NodeState = Literal["online","stale","offline"]`; `node_state(node: Mapping[str, Any], ports: Mapping[str, Mapping[str, Any]] | None, attached_clients: int) -> tuple[NodeState, list[str]]` with evidence strings `port_link_up`, `clients_attached`, `port_labels_blank` (spec 6; AR-002).
  - `assumptions.ASSUMPTIONS: tuple[Assumption, ...]` with AR-001 to AR-007 from spec 9, using the shared `registry.Assumption`.

- [ ] **Step 1: Run the sanitiser** on both capture sets into `sim/fixtures/`. Expected: nine files per set, counts printed, no values.
- [ ] **Step 2: Write failing tests**

```python
@pytest.mark.parametrize("path", all_fixture_files())
def test_fixture_clean(path):
    text = path.read_text()
    assert not [m for m in MAC_RE.findall(text) if not m.upper().startswith("AA:BB:CC:00:00:")]
    assert not [ip for ip in IPV4_RE.findall(text) if not in_doc_ranges(ip)]
    assert not secret_shaped_keys(text)

def test_onboarding_nodes_and_attachment(healthy):
    o = parse_onboarding(healthy("onboarding.txt"))
    assert len(o["nodes"]) == 2 and set(o["attached"]) <= {n["mac"].upper() for n in o["nodes"]}

def test_strip_secrets_nested():
    assert strip_secrets({"a": {"wl0_wpa_psk": "x", "ok": 1}}) == {"a": {"ok": 1}}

def test_parse_failure_has_no_body():
    with pytest.raises(ParseFailed) as e: parse_port_status("<html>secret-ish</html>")
    assert "secret-ish" not in str(e.value)

def test_bands_from_nband():
    assert [band_from_nband(v) for v in ("2", "1", "4", "")] == ["2.4GHz", "5GHz", "6GHz", None]

@pytest.mark.parametrize("rec,expected", [
    ({"nickName": "Den TV", "name": "LGwebOSTV", "vendor": "LG"}, ("Den TV", "nickname")),
    ({"name": "Espressif", "vendor": "Espressif"}, ("Espressif", "vendor")),
    ({"name": "laptop-1", "vendor": "Lenovo"}, ("laptop-1", "dhcp")),
    ({}, ("AA:BB:CC:00:00:09", "mac")),
])
def test_name_and_source(rec, expected):   # Review Focus 5
    assert name_and_source(rec, "AA:BB:CC:00:00:09") == expected

def test_stale_node_detected(stale_node_bundle):
    state, ev = node_state(*stale_node_bundle.node_inputs("node"))
    assert state == "stale" and "port_link_up" in ev

def test_healthy_node_online(healthy_bundle):
    assert node_state(*healthy_bundle.node_inputs("node"))[0] == "online"

def test_powered_off_node_is_offline_not_stale():
    assert node_state({"online": "0"}, None, 0) == ("offline", [])
    assert node_state({"online": "0"}, {"L1": {"is_on": "0", "ui_display": ""}}, 0)[0] == "offline"

def test_ethernet_backhaul(healthy_bundle):
    assert decode_backhaul(healthy_bundle.node("node")) == ("ethernet", "16")

def test_library_request_types_cover_allowlist():
    assert set(LIBRARY_REQUEST_TYPES) >= READ_ENDPOINTS - {"login.cgi", "Logout.asp"}
```

- [ ] **Step 3: Run** `pytest tests/test_fixtures_clean.py tests/test_parse.py tests/test_derive.py -q`. Expected: FAIL.
- [ ] **Step 4: Implement** `parse.py`, `derive.py`, `assumptions.py`; `tests/test_assumptions.py` as webos, cross-checking ids cited in code (`ASSUMPTION AR-...`) against the registry (README and checklist checks are added in Tasks 12 and 13).
- [ ] **Step 5: Verify** full suite, ruff, mypy; `git diff --cached | grep -E "192\.168\.|wpa_psk\"\s*:\s*\"[^<]"` prints nothing.
- [ ] **Step 6: Commit** and open the PR.

Done when: CI green; owner has reviewed the fixtures.

---

### Task 4: Data layer, cache, sim mode, server wiring

**Files:**
- Create: `src/asusrouter_mcp/{cache.py,data.py,context.py}`, `src/asusrouter_mcp/reads/{__init__.py,common.py,status.py,clients.py,topology.py,wan.py,wifi.py,firmware.py}` (the six as stubs), `tests/contract/__init__.py` helper
- Modify: `src/asusrouter_mcp/server.py`, `src/asusrouter_mcp/cli.py` (wire `sim`), `src/asusrouter_mcp/sim/fake_router.py` (serve a fixture profile), `pyproject.toml` (package-data `sim/fixtures/*/*`)
- Test: `tests/test_cache.py`, `tests/test_data.py`, `tests/test_sim.py`, `tests/test_server.py`

**Interfaces:**
- Consumes: `RouterClient`, `FakeRouter`, all `parse.*`, `Config`, `errors.*`.
- Produces:
  - `cache.Freshness` (frozen dataclass): `stale: bool`, `age_seconds: float`, `stale_reason: str | None`.
  - `cache.TtlCache(clock: Callable[[], float] = time.monotonic)`; `async get(key: str, ttl: float, fetch: Callable[[], Awaitable[T]]) -> tuple[T, Freshness]`: single-flight per key; on `RouterError` returns the last value with `stale=True`, `stale_reason=err.code`, else re-raises.
  - `data.Group = Literal["clients","status","wan","topology","wifi","firmware"]`; `data.TTL: Mapping[Group, float]` = clients 30, status 30, wan 30, topology 60, wifi 300, firmware 3600.
  - `data.SOURCES`: source name -> (endpoint, params or hook calls, parser) for `onboarding`, `update_clients`, `port_status` (`node_mac=all`), `firmware`, `devicemap`, `hook_main`, `hook_identity`, `hook_wan`, `hook_wlan`. `data.GROUP_SOURCES: Mapping[Group, tuple[str, ...]]` per spec 5.4.
  - `data.RouterData(client: RouterClient, cache: TtlCache)`; `async fetch(group: Group) -> tuple[dict[str, Any], Freshness]` returning `{source_name: parsed}`.
  - `context.AppContext` (dataclass): `config: Config`, `data: RouterData | None`; `context.require_data(ctx: AppContext) -> RouterData` raising `NotConfigured(ctx.config.problems)`.
  - `reads.common.Envelope` (TypedDict): `system: str`, `generated_at: str` (ISO 8601 UTC), `stale: bool`, `age_seconds: NotRequired[float]`, `stale_reason: NotRequired[str]`; `reads.common.envelope(config: Config, fresh: Freshness) -> Envelope`; `reads.common.tool_error(err: RouterError) -> ToolError` (MCP tool error, one-line message, `code` in structured content).
  - Each `reads/<name>.py` exposes `register(mcp: MCPServer, ctx: AppContext) -> None`; Task 4 ships them as no-ops except `status`, which keeps the not-configured answer.
  - `server.build_server(config: Config) -> MCPServer` registers the six modules in fixed order: status, clients, topology, wan, wifi, firmware.
  - `cli sim [--profile healthy|stale_node|hook_fallback] [--transport stdio|http]`: starts `FakeRouter` on `127.0.0.1:0` serving the profile over HTTP, and the server pointed at it with `allow_insecure_http=True` (sim only).
  - `tests/contract.assert_schema_snapshot(tool_name: str) -> None`: compares the tool's `outputSchema` from `list_tools` with `tests/contract/<tool>.schema.json`; `UPDATE_SNAPSHOTS=1` rewrites it.

- [ ] **Step 1: Write failing tests**

```python
async def test_cache_single_flight(clock):
    calls = 0
    async def fetch(): nonlocal calls; calls += 1; await anyio.sleep(0); return 1
    await gather(*(cache.get("clients", 30, fetch) for _ in range(5)))
    assert calls == 1

async def test_cache_serves_stale_on_router_error(clock): ...  # value, then Unreachable after ttl -> (value, Freshness(stale=True, stale_reason="unreachable"))
async def test_cache_raises_without_previous_value(): ...     # Unreachable propagates
async def test_fetch_clients_group_uses_two_sources(sim_router): ...  # keys == {"onboarding", "update_clients"}
async def test_every_allowlisted_nvram_key_present_in_fixtures(): ...   # or listed in a documented ABSENT_ON_TEST_HARDWARE set
async def test_sim_serves_both_profiles(): ...
async def test_server_lists_six_tool_names_in_order(): ...  # only status registered yet is fine; names list asserted in Task 10's PR
```

- [ ] **Step 2: Run** the new tests. Expected: FAIL.
- [ ] **Step 3: Implement** the interfaces above.
- [ ] **Step 4: Verify** full suite; `mcp-server-asusrouter sim --profile stale_node` answers `asusrouter_get_status` over stdio via `scripts/smoke_stdio.py`.
- [ ] **Step 5: Commit** and open the PR.

Done when: CI green, including the Alpine smoke test against `sim`.

---

### Tasks 5 to 10: one read tool each

Common to all six (each task owns only its `reads/<name>.py`, its test file, and its `tests/contract/<tool>.schema.json`):

- **Consumes:** `AppContext`, `require_data`, `RouterData.fetch`, `envelope`, `tool_error`, `derive.*`, `Config`, shared `tools.READ_ONLY` and `remote.tier`.
- **Shape:** `async build_<name>(data: RouterData, config: Config, **args) -> <Name>Payload` (pure apart from `data.fetch`), and `register(mcp, ctx)` adding `@mcp.tool(name="asusrouter_<...>", title=..., annotations=READ_ONLY)` with `@tier("read")`, returning the TypedDict (which becomes the output schema). `RouterError` becomes `tool_error(err)`.
- **Tests:** each test file runs `build_<name>` against `RouterData` backed by `FakeRouter` serving the `healthy` and `stale_node` fixtures, calls `assert_schema_snapshot`, and asserts `generated_at`, `system`, and `stale` are present.
- **Done when:** CI green; snapshot committed.

#### Task 5: `asusrouter_get_status` (`reads/status.py`)

`StatusPayload(Envelope)`: `model`, `firmware`, `uptime_seconds`, `cpu_percent`, `ram_percent`, `wan_up: bool`, `nodes: dict[NodeState, int]`, `clients: {online, wired, wireless: dict[Band, int]}`, `warnings: list[Warning]` (`{code, message}` with codes `stale_node`, `node_offline`, `firmware_update`, `wan_down`, `insecure_http`, `data_stale`), `capabilities: list[str]`, `limitations: list[str]`. Sources: groups `status`, `topology` (for node states), `firmware`.

```python
async def test_status_warns_stale_node_on_stale_fixture(stale): assert "stale_node" in codes(await build_status(stale, CFG))
async def test_status_no_node_warning_on_healthy(healthy): assert not {"stale_node","node_offline"} & codes(await build_status(healthy, CFG))
async def test_status_lists_insecure_http_limitation(healthy): ...
async def test_status_not_configured_names_variables(): ...   # tool call with empty config -> code not_configured, message names ASUSROUTER_HOST
```

#### Task 6: `asusrouter_list_clients` (`reads/clients.py`)

Arguments `node: str | None`, `connection: Literal["wired","wireless","2.4GHz","5GHz","6GHz"] | None`, `online: bool | None = True`, `query: str | None`. `ClientsPayload(Envelope)`: `count: int`, `clients: list[ClientRow]` with the spec 6 fields. Node attachment from `attached` (online clients); offline clients get `node_mac: None`. Rows sorted by `node_mac`, then `name`.

```python
async def test_every_online_client_has_a_node(healthy): assert all(r["node_mac"] for r in rows(await build_clients(healthy, CFG)))
async def test_guest_flag_not_from_connection_suffix(healthy): assert not all(r["guest"] for r in wireless_rows(...))
async def test_filter_by_node_label(healthy): ...
async def test_filter_6ghz(healthy): assert all(r["band"] == "6GHz" for r in rows(await build_clients(healthy, CFG, connection="6GHz")))
async def test_query_matches_ip_and_name(healthy): ...
async def test_client_on_unknown_node_has_null_label(): ...   # crafted onboarding with an extra node MAC (Review Focus 3)
```

#### Task 7: `asusrouter_get_topology` (`reads/topology.py`)

`TopologyPayload(Envelope)`: `nodes: list[NodeRow]` with spec 6 fields (`state`, `state_evidence`, `backhaul`, `re_path`, `ports`, `client_counts`). Router first.

```python
async def test_stale_fixture_marks_node_stale_with_evidence(stale): ...  # state == "stale", "port_link_up" in evidence
async def test_healthy_fixture_node_online_ethernet(healthy): ...        # state "online", backhaul "ethernet", re_path "16"
async def test_ports_have_labels_on_healthy(healthy): ...
```

#### Task 8: `asusrouter_get_wan` (`reads/wan.py`)

`WanPayload(Envelope)`: `link_up`, `internet_up`, `connection_type`, `wan_unit`, `uptime_seconds`, `address_present: bool`, `ip`, `gateway`, `dns` (`NotRequired`, only when `show_wan_addresses`).

```python
async def test_wan_addresses_hidden_by_default(healthy): assert "ip" not in await build_wan(healthy, CFG)
async def test_wan_addresses_shown_with_flag(healthy): assert (await build_wan(healthy, CFG_SHOW))["ip"].startswith("203.0.113.")
```

#### Task 9: `asusrouter_get_wifi` (`reads/wifi.py`)

`WifiPayload(Envelope)`: `radios: list[RadioRow]` (`interface`, `band` from `nband`, `enabled`, `ssid`, `hidden`, `channel`, `width`, `security`, `clients`), `guest_networks: list[GuestRow]` (`index`, `band`, `enabled`, `ssid`, `lan_access`, `expires`).

```python
async def test_third_radio_is_6ghz(healthy): assert [r["band"] for r in (await build_wifi(healthy, CFG))["radios"]] == ["2.4GHz", "5GHz", "6GHz"]
async def test_no_secret_anywhere(healthy): assert not secret_shaped_keys(json.dumps(await build_wifi(healthy, CFG)))
async def test_missing_radio_omitted(): ...   # crafted hook_wlan with wl2_nband "" -> two radios (Review Focus 4)
```

#### Task 10: `asusrouter_get_firmware` (`reads/firmware.py`)

`FirmwarePayload(Envelope)`: `nodes: list[{mac, label, model, current, update_available: bool | None, latest: str | None}]`, `last_check_state: str | None`. Never requests a check.

```python
async def test_firmware_per_node(healthy): assert len((await build_firmware(healthy, CFG))["nodes"]) == 2
async def test_no_update_means_latest_none(healthy): ...
async def test_server_lists_all_six_tools_in_order(): assert tool_names() == ["asusrouter_get_status", "asusrouter_list_clients", "asusrouter_get_topology", "asusrouter_get_wan", "asusrouter_get_wifi", "asusrouter_get_firmware"]
```

(The last test lands in whichever of Tasks 5 to 10 merges last; the queue's merge order names it.)

---

### Task 11: Deploy files

**Files:**
- Create: `deploy/alpine/{install.sh,run.sh,mcp-server-asusrouter.initd,env.example,smoke-test.sh}`, `deploy/alpine/commit.sh` (synced), `deploy/cloudflared/ingress.example.yml`
- Test: CI Alpine job runs `install.sh` in an `alpine:3` container then `smoke-test.sh` against `sim`

As webos: `install.sh` creates user and group `mcp-asusrouter`, installs to a venv, puts `env.example` at `/etc/mcp-server-asusrouter/env` (0640 root:mcp-asusrouter) only if absent, never overwrites env or data; `initd` uses `supervise-daemon`; `env.example` lists every variable from spec 5.1 with placeholders (`ASUSROUTER_HOST=192.0.2.1`). `ingress.example.yml`: hostname `mcp.example.com`, path `^/asusrouter/mcp`, service `http://127.0.0.1:8709`.

Done when: CI Alpine job green; `shellcheck deploy/alpine/*.sh` clean.

---

### Task 12: README and changelog

**Files:** `README.md`, `CHANGELOG.md`, `docs/OUT_OF_SCOPE.md`; modify `tests/test_assumptions.py` to check README cites every AR id it relies on.

Sections: what it reads (and that it never writes in v1), prerequisites (stock ASUSWRT, HTTPS enabled, admin account), tested hardware table (ZenWiFi BT8 3.0.0.6.102.58601 router, ZenWiFi BD5 3.0.0.6.102_58395 node), install (pip and Alpine), configuration table, getting the fingerprint with `doctor`, re-pinning after firmware updates, transports (stdio, HTTP behind Cloudflare Access), the six tools with example output from `sim`, safety model (allowlist, pinned TLS, redaction tiers, back-off), known limits (wired clients behind unmanaged switches credited to the router; backhaul known only for ethernet; stale-node heuristics), what it will never do, v2 plans (held). `OUT_OF_SCOPE.md`: SSH, NVRAM passthrough, MQTT, JSON API, auto-remediation, the never-ever actions.

Done when: CI green; no dashes; placeholders only.

---

### Task 13: Hardware checklist

**Files:** `HARDWARE_VALIDATION.md`; modify `tests/test_assumptions.py` so every AR id has a checklist step.

**Needs the owner:** the hardware pass itself (phase 3, via hardware-run), after v1 merges.

Read-only steps only, each naming the AR id it verifies: doctor fingerprint and pin; status on a healthy mesh; clients per node against the web UI's client list; topology states and ethernet backhaul (AR-001); band labels against the web UI's wireless pages (AR-003); guest clients if a guest network is in use (AR-004); session coexistence with the web UI and app (AR-005); firmware versions per node (AR-007); re-pin after the next firmware update (AR-006, deferred); stale node when it next happens (AR-002, deferred).

Done when: CI green.

---

## Held issues (v2, designed in spec 11, released 2026-12-29)

All: **Runs after** the v1 hardware pass and the owner's explicit go, both given. H2 to H6 **Build on** H1. H1 (#14) is built; H2 to H6 are #15 to #19, and each is built once its module is in `write_tools/`.

| # | Task | Files | Key tests |
|---|---|---|---|
| H1 | Write framework: `ASUSROUTER_ENABLE_WRITES`/`_DISRUPTIVE`, write allowlist built only when enabled, preview and confirm tokens (2 min, single use, bound to tool, args, state hash), read-back verification; remove the v1 "no write endpoint" guard in favour of a guard that only `writes.py` may name them | `writes.py`, `confirm.py`, `config.py`, `tests/test_writes.py` | tools absent without the flag; token reuse refused; state change between preview and confirm refused; never-ever action names absent from the package |
| H2 | Block or unblock a client's internet access (`everyday`) | `write_tools/clients.py` | preview shows current block list; read-back confirms |
| H3 | Guest network on or off (`everyday`) | `write_tools/guest.py` | only existing guest slots; no SSID or key changes |
| H4 | LEDs on or off (`everyday`) | `write_tools/led.py` | read-back of LED state |
| H5 | Port forward add or remove (`costly`) | `write_tools/port_forward.py` | preview lists the exposed LAN host and port; duplicate refused |
| H6 | Reboot the router or one AiMesh node (`power-off`, disruptive flag) | `write_tools/reboot.py` | refused without the disruptive flag; preview names the clients that will drop; hardware step: does a node reboot reach a stale node |
