# mcp-server-asusrouter: design

Status: draft for owner review, 2026-12-02. Phase 0 spike and phase 1 decisions are complete; nothing is built yet. (Since then: version 1 is built and had its first hardware pass on 2026-12-04, and the owner released the writes in section 11 on 2026-12-29.)

## 1. Intent

An MCP server that answers questions about a stock ASUSWRT router and its AiMesh nodes: who is on the network, where they are attached, whether the mesh is healthy, what the WAN is doing, how the radios are set, and whether firmware is current.

It has two audiences:

1. A person asking an assistant ("which devices are on the upstairs node?", "is the mesh healthy?", "is there a firmware update?").
2. Inventory and monitoring tools that poll it for stable, typed, documented payloads. These are generic consumers; nothing in the server assumes any particular one. They connect over MCP like any other client (over HTTP, with a Cloudflare Access service token on the `read` tier); there is no separate JSON API.

It is read-only in v1, and by default after it. Writes are designed here (section 11) and are opt-in.

### Why the server exists rather than a script against the library

The `asusrouter` library (Apache-2.0) knows the router's endpoints and response formats well, but its connection object is unsafe to point at a router you care about without supervision:

- After any data read it can write to the router (an LED-state restore when it decides the router rebooted).
- On every connect it probes every tool endpoint, including `netool.cgi` (ping, traceroute).
- TLS verification is off by default, and it silently falls back to HTTP, where the login is base64 credentials.
- On an authorization error it re-logs in and retries with no upper bound.
- It marks every wireless client as a guest on current firmware, and labels the BT8's 6 GHz radio `5ghz2`.

The server's value is a read path that cannot write, cannot fall back to plaintext, backs off politely, and reports what the router actually says, including when the router is wrong.

## 2. Goals, non-goals, anti-goals

Goals:

- Six read-only tools (section 6) that cover clients, AiMesh topology, WAN, Wi-Fi radios, firmware, and overall status.
- Per-node client attachment for wired and wireless clients, with the name and where the name came from.
- Detect and report a stale AiMesh node: one the router marks offline while evidence says it is alive.
- Payloads stable enough to build on: typed, snapshotted, versioned with the package.
- Safe by construction: no write code path in v1, TLS pinned, secrets never requested.

Non-goals:

- SSH or telnet transport, raw NVRAM reads or writes, command passthrough.
- Multiple independent router systems in one instance (run a second instance instead).
- VPN, DDNS, parental controls, speedtest, LED state, Aura, traffic counters in v1.
- MQTT or any push channel.
- A plain JSON HTTP API alongside MCP.
- Automatic remediation (for example rebooting a stuck node on a schedule). Anyone who wants that builds it outside this server, for example in Home Assistant.

Anti-goals (would make the server a failure even if it works):

- Any write to the router from a v1 build, including writes the library would make on its own.
- Any request to an endpoint not on the allowlist.
- A Wi-Fi password, RADIUS key, or any other secret in a response, a log line, a fixture, or an error.
- Silent plaintext: credentials over HTTP without an explicit opt-in.
- Guessing. Where the router does not report something (backhaul type, node health), the server says it does not know rather than inventing a value.

Never, at any version: firmware flash, factory reset, AiMesh rebuild or node removal, admin credential change.

## 3. Constraints

- Python `>=3.12`, CI matrix 3.12, 3.13, 3.14. ruff `E,W,F,I,UP,B,SIM`, line length 120, mypy clean.
- MIT license. Author "Nicholas E. Andrade".
- `mcp>=2.3,<3`; `asusrouter>=2.0.2,<2.1` (parsers only, section 5.3); `aiohttp` bounded to the range the library accepts.
- Shared code from `SDNick484/mcp-server-shared` via `scripts/sync_shared.py` and `shared.lock`, all modules taken (no `exclude`). Synced copies are never hand-edited.
- Every tool carries MCP annotations (the shared `READ_ONLY` preset in v1) and a `@tier(...)`.
- Placeholders only in tracked files: `192.0.2.1`, `router.example.com`, `node-1`, `AA:BB:CC:00:00:01`, `203.0.113.x` for WAN.
- Credentials from env or an env file outside the repo, never logged (shared `logsafe`).
- Runtime target: a small Alpine LXC under OpenRC, HTTP transport bound to `127.0.0.1`, published by cloudflared with Cloudflare Access in front. Lean on memory: the host has 3 GB shared across many services.

## 4. What the router actually does (phase 0 findings)

Measured on a ZenWiFi BT8 (firmware 3.0.0.6.102.58601, stock) with one ZenWiFi BD5 node on ethernet backhaul (3.0.0.6.102_58395), library 1.21.3, all read-only.

| Topic | Finding |
|---|---|
| Timing | Login plus identity 0.66 s. Every data domain cold in 1.08 s total; clients 125 to 156 ms; others 20 to 100 ms. |
| Session | One API session stayed valid for 15 minutes. It coexists with a second API login from the same host, with the web UI and the ASUS app from another IP (login and logout), and an API login and logout does not end a web UI session. |
| Expiry | A dead token causes one transparent re-login (about 1.1 s). |
| Client attachment | `ajax_onboarding.asp` `get_allclientlist` keys every connected client by node MAC and connection (`2G_1`, `5G_2`, `6G_1`, `wired_mac`, ...). Every node MAC matched the AiMesh list. `update_clients.asp` records also carry `amesh_papMac` (parent node) for most clients. |
| Wired clients | Credited to the node whose port they are seen on. Clients behind a plain switch on the router's segment are credited to the router, which is the truth at layer 2. |
| Names | Per record: `nickName` (user-set, about 40%), `name` (DHCP or discovery, about 99%), `vendor` (about 90%), device-type icon class. In some records `name` equals `vendor`. The library merges these into one field and loses the source. |
| Guest flag | The library marks every wireless client as guest (it reads the connection suffix as a guest index). Raw `isGN` and `sdn_idx` are the reliable fields. |
| Bands | Identity reports radios `2ghz, 5ghz, 5ghz2` on the BT8, a 2.4/5/6 GHz model. AiMesh `ap6g` fields are populated and `ap5g1` is empty. The real band comes from `wl{n}_nband`, which the library does not request. |
| Stale node | Observed live, then fixed by a node reboot. Stuck: `online=0`, `level=0`, `re_path=0`, backhaul and radio fields empty, port labels blank, yet the node's LAN link is up in `get_port_status.cgi` and wireless clients stay attached under it. On the node itself every TCP port was closed. Healthy: `online=1`, `re_path=16`, port labels filled, management ports open. The owner reports the stuck state recurs and blocks firmware updates on the node until it is rebooted. |
| Backhaul | Healthy ethernet-backhaul node: `re_path=16` with no wireless parent fields. The library does not decode `re_path`. |
| Empty or broken domains | SYSTEM has no data mapping and stalls 15 s on its second request. FLAGS, DSL, SYSINFO, and TEMPERATURE return nothing on this hardware. |
| Secrets in reads | The library's WLAN request includes `wl{n}_wpa_psk`, `wl{n}_key`, and `wl{n}_radius_key`. WAN and devicemap return WAN IP, gateway, DNS. AiMesh returns node room aliases and backhaul SSIDs. |
| Firmware | `detect_firmware.asp` gives update state and the available version per node (`newfwver` on nodes). |
| Unrecognised firmware | An unparseable version string only logs a warning. One missing identity key fails the library's whole connect (we read identity ourselves, tolerantly). |

## 5. Architecture

Layout follows `mcp-server-webos`:

```
src/asusrouter_mcp/
  __init__.py        version
  cli.py             serve | doctor | sim
  config.py          env and env-file loading, validation
  client.py          our HTTP client: login, logout, allowlisted reads, back-off
  allowlist.py       the read allowlist (endpoints, appGet hooks, nvram keys) and the secret deny pattern
  tls.py             pinned-fingerprint aiohttp session, fingerprint fetch for doctor
  parse.py           calls the library's endpoint readers; strips secrets; returns plain dicts
  cache.py           per-domain TTL cache, single-flight, stale fallback
  derive.py          name source, band labels, guest flag, re_path decoding, stale-node evidence
  payloads.py        TypedDicts for every tool output (the contract)
  redact.py          WAN address hiding
  server.py          MCPServer, the six tools
  assumptions.py     registry of unverified assumptions (ids AR-001...)
  doctor.py          connection and fingerprint checks
  sim/               fake router serving sanitised fixtures
  (synced from shared) remote.py logsafe.py tasks.py ratelimit.py registry.py lookup.py tools.py feedback.py
```

### 5.1 Configuration

Env vars (the env file lands at `/etc/mcp-server-asusrouter/env` on the host, mode 0640, owner root, group the service user, as the siblings' `install.sh` does):

| Var | Default | Meaning |
|---|---|---|
| `ASUSROUTER_HOST` | required | Router hostname or IP. |
| `ASUSROUTER_USERNAME`, `ASUSROUTER_PASSWORD` | required | Admin login. A read-only account is not offered by stock firmware. |
| `ASUSROUTER_PORT` | 8443 | HTTPS port. |
| `ASUSROUTER_TLS_SHA256` | required unless insecure HTTP | Pinned SHA-256 of the router's leaf certificate (hex, colons optional). |
| `ASUSROUTER_ALLOW_INSECURE_HTTP` | false | Use plain HTTP. Listed as a limitation in `get_status` when on. |
| `ASUSROUTER_SHOW_WAN_ADDRESSES` | false | Show WAN IP, gateway, DNS, DDNS hostname. |
| `ASUSROUTER_SYSTEM_LABEL` | `default` | Stable label for this router system, carried in every payload. |
| `ASUSROUTER_ENABLE_WRITES`, `ASUSROUTER_ENABLE_DISRUPTIVE` | false | The write tools, and those that reboot something (section 11). The second does nothing without the first. |
| `MCP_HTTP_BIND`, `MCP_HTTP_PORT`, `MCP_HTTP_PATH` | `127.0.0.1`, `8709`, `/asusrouter/mcp` | HTTP transport, as in the siblings. |

Missing required values do not stop the server, as in the siblings: it starts (stdio or HTTP), and every tool returns `not_configured` with a hint naming the missing variables, never echoing a value. `doctor` exits non-zero in that state. Local stdio use (for example Claude Desktop) is in scope, and the siblings' three-OS stdio smoke job is kept.

### 5.2 Client and allowlist

`client.py` owns the only `aiohttp.ClientSession`. It:

- Logs in with `POST login.cgi` (`login_authorization` = base64 `user:pass`), keeps the `asus_token` cookie, sends the headers the router requires (User-Agent `asusrouter--DUTUtil-` as the library does, Referer).
- Exposes `read(endpoint, params)` only. `endpoint` must be in `READ_ENDPOINTS`; for `appGet.cgi` every hook function must be in `READ_HOOKS` and every `nvram_get` key in `READ_NVRAM_KEYS`. Anything else raises before a socket is touched.
- Has no `apply.cgi`, `applyapp.cgi`, `netool.cgi`, `set_ledg.cgi`, or `get_diag_*` path. There is no write method on the class at all. With writes enabled, a subclass in `writes.py` adds one (section 11), and only that file names the endpoint.
- Logs out with `Logout.asp` on shutdown.

v1 read allowlist:

| Endpoint | Used for |
|---|---|
| `login.cgi`, `Logout.asp` | session |
| `ajax_onboarding.asp` | AiMesh nodes (`get_cfg_clientlist`), per-node clients (`get_allclientlist`, `get_wiredclientlist`, `get_wclientlist`) |
| `update_clients.asp` | client records (`fromNetworkmapd`), unless the page is a stub (below) |
| `get_port_status.cgi` with `node_mac=all` | per-node port links and labels |
| `detect_firmware.asp` | firmware update state |
| `ajax_status.xml` | boot time, WAN link summary (devicemap) |
| `appGet.cgi` | hooks below |

`READ_HOOKS`: `nvram_get`, `cpu_usage`, `memory_usage`, `netdev`, `get_wan_unit`, `get_clientlist`. Uptime comes from devicemap's boot time, not a hook. `READ_NVRAM_KEYS`: identity (`productid`, `firmver`, `buildno`, `extendno`, `label_mac`, `lan_hwaddr`, `odmpid`), WAN keys from the library's WAN map, radio keys per `wl{n}` and `wl{n}.{m}` (`nband`, `radio`, `ssid`, `channel`, `chanspec`, `bw`, `closed`, `auth_mode_x`, `crypto`, `bss_enabled`, `lanaccess`, `expire`), and `wl_ifnames`. Exact lists are the builder's to finalise from the library's maps, subject to the deny rule.

`get_clientlist` is there for one case: the upstream library says newer firmware serves an `update_clients.asp` with no client data in it (a stub whose page loads the list through this hook), which would otherwise leave the server with no client records at all (AR-016, never seen on hardware). It is asked for only after the page has answered with the stub, never beside a page that carries data, and it takes no argument: `check_request` refuses one. The library's companion hook for clients seen in the past, `get_clientlist_from_json_database`, is not on the list, because no tool uses it.

Deny rule, enforced by a test over the allowlist and at runtime in `parse.py`: any key matching `(?i)(psk|passwd|password|_key$|radius_key|secret|token|cookie|wpa_|serial_no|http_username)` is never requested, and is dropped from any parsed response before it reaches the cache.

### 5.3 Parsing

`parse.py` passes raw response text to a reader for that endpoint, then applies the deny rule. For `ajax_onboarding.asp`, `get_port_status.cgi`, `detect_firmware.asp`, and `appGet.cgi` the reader is the library's (`asusrouter.modules.endpoint.get_endpoint_reader(endpoint)`). asusrouter 2.x has no reader for `update_clients.asp` or `ajax_status.xml`, so `parse.py` owns those two, following the 1.21 readers (the second on `xmltodict`, with entity expansion refused); golden files generated from the 1.21 readers hold their output on both fixture sets. Where the library's `process_*` helpers are pure and correct (for example CPU and RAM), the builder may call them; where they are wrong on current firmware (client guest flag, band labels), `derive.py` works from the raw dicts instead. It returns plain dicts. It does not construct `AsusRouter`, `Connection`, or the typed client objects. A reader failure becomes a typed `ParseError` naming the endpoint, with no response body in the message.

Depending on reader functions is a coupling to library internals; the `<2.1` bound plus fixture tests are the guard, and a new minor version moves the bound only when the fixture suite passes on it.

### 5.4 Session, back-off, and cache

- One session, created lazily on the first tool call, logged out on shutdown.
- On an expired or rejected token: one immediate re-login, then retry the request once.
- If that fails: back-off 30 s, 60 s, 120 s, ... capped at 15 minutes, with jitter. While backing off, tools serve stale data (below) instead of hitting the router.
- Stop and stay stopped (until restart or a config change) on bad credentials (code 3), captcha (10), reset required (11). On a lockout (7) wait the router's `remaining_lock_time` before trying again.
- Login attempts are additionally capped by a shared `ratelimit` token bucket (for example 6 per hour) so no path can hammer the login page.

Cache, per data group, with single-flight (concurrent calls share one in-flight fetch):

| Group | TTL | Sources |
|---|---|---|
| clients | 30 s | onboarding, update_clients (the `get_clientlist` hook in its place once the page has answered with a stub, 5.2) |
| status | 30 s | cpu/memory/netdev/uptime hooks, devicemap, onboarding node summary |
| wan | 30 s | WAN hooks, devicemap |
| topology | 60 s | onboarding, port status |
| wifi | 5 min | radio nvram keys, onboarding (client counts) |
| firmware | 1 h | detect_firmware, onboarding (`fwver`, `newfwver`) |

When the router cannot be reached or the session is backing off, a tool returns the last good payload with `stale: true`, `age_seconds`, and `stale_reason`. With no previous data it returns a tool error that says why (unreachable, TLS mismatch, credentials refused, locked out for N s).

### 5.5 TLS

- HTTPS by default. `tls.py` builds the session with `aiohttp.TCPConnector(ssl=aiohttp.Fingerprint(sha256))`. A wrong certificate fails in the handshake.
- No HTTP fallback, no HTTP-to-HTTPS upgrade dance. Plain HTTP only with `ASUSROUTER_ALLOW_INSECURE_HTTP=true`.
- On a fingerprint mismatch the error shows the fingerprint the router now presents (not secret), says the most likely cause is a firmware update regenerating the certificate, and says to check the router before re-pinning.
- `doctor` fetches and prints the fingerprint without sending credentials, then optionally checks login with the configured credentials (logging out after).

## 6. Tools (v1)

All read-only, `READ_ONLY` annotations, tier `read`, TypedDict output schemas. Every payload carries `system` (the label), `generated_at`, `stale`, and when stale `age_seconds` and `stale_reason`. MACs are uppercase colon form.

**Online client.** One definition, used by the first three tools (`derive.place_clients`): a client is online when its own `update_clients` record says so (`isOnline` 1), and an AiMesh node is not a client. This is the list the web UI's Network Map showed in the 2026-12-04 hardware pass (`HARDWARE_VALIDATION.md`, step 9). A MAC listed under a node with no record has `online` null and is not counted. An online wired client in no node's list is on the router (section 4). `get_status` and `get_topology` read the `clients` group for their counts; if it cannot be parsed, the counts are null and the rest of the answer stands.

### `asusrouter_get_status`

Call first. Router model, firmware, uptime, CPU and RAM use, WAN up or down, node count and how many are in each `state`, client counts (online, wired, wireless by band; a client whose band is not reported is in `online` only), and `warnings`: stale node, node offline, firmware update available, WAN down, insecure HTTP, data stale. Also `capabilities` and `limitations` in the siblings' shape (for example "wired clients behind an unmanaged switch are credited to the router", "backhaul type known only for ethernet").

### `asusrouter_list_clients`

Arguments: `node` (MAC or label), `connection` (`wired`, `wireless`, `2.4GHz`, `5GHz`, `6GHz`), `online` (default `true`; `false` for offline only, `null` for all), `query` (substring over name, nickname, vendor, IP, MAC). Rows:

`mac`, `ip`, `name`, `name_source` (`nickname` | `dhcp` | `vendor` | `mac`), `nickname`, `dhcp_name`, `vendor`, `device_type`, `online`, `connection` (`wired` | `wireless`), `band` (`2.4GHz` | `5GHz` | `6GHz` | null), `node_mac`, `node_label`, `guest` (from `isGN`/`sdn_idx`, never the connection suffix), `rssi`, `rx_rate`, `tx_rate`, `connected_seconds`.

Name precedence: nickname, then DHCP name unless it equals the vendor, then vendor, then MAC.

### `asusrouter_get_topology`

Per node: `mac`, `label` (the router's alias for the node, for example a room), `model`, `firmware`, `role` (`router` | `node`), `router_reports_online`, `state`, `state_evidence`, `backhaul` (`ethernet` when `re_path=16` with no wireless parent, a band when the parent fields name one, otherwise `unknown` with the raw `re_path` value), `ports` (label, up, link rate), and `client_counts` (wired, per band, total: the online clients on the node). Beside the nodes, `clients_on_no_listed_node` counts online clients on a node the list does not name, so that it and the totals add up to `clients.online` in `get_status`.

`state` is one of:

- `online`: the router reports the node online.
- `stale`: the router reports it offline, and at least one sign of life is present: a port link up in `get_port_status.cgi`, or clients attached under it in `get_allclientlist`. Blank port labels are recorded as supporting evidence but never make a node stale on their own.
- `offline`: the router reports it offline and there is no sign of life. A powered-off node lands here, not in `stale`.

`state_evidence` lists the observed reasons (for example `port_link_up`, `clients_attached`, `port_labels_blank`). Both `stale` and `offline` raise a `get_status` warning, with different codes (`stale_node`, `node_offline`); a node with no sign of life is never called stale.

### `asusrouter_get_wan`

Link state, internet state, connection type (DHCP, static, PPPoE...), WAN unit in use, uptime. `ip`, `gateway`, `dns` appear only with `ASUSROUTER_SHOW_WAN_ADDRESSES=true`; otherwise `address_present: true|false`.

### `asusrouter_get_wifi`

Per radio: interface, band (from `nband`), enabled, SSID, hidden, channel, width, security mode (not the key), client count. Guest networks: index, band, enabled, SSID, LAN access, expiry. Never a password or key.

### `asusrouter_get_firmware`

Per node: model, current version, `update_available`, `latest_version` when known. Plus the router's last check state. Does not trigger a check (that is an `apply.cgi` action).

## 7. Errors

Typed errors with stable codes, surfaced as MCP tool errors with a one-line human message: `not_configured`, `unreachable`, `tls_mismatch`, `credentials_refused`, `locked_out` (with seconds), `captcha_required`, `reset_required`, `parse_failed` (with endpoint), `backing_off` (with seconds). No response bodies, credentials, or tokens in any message or log.

## 8. Redaction

1. Secrets: never requested; stripped if present; never logged. Not configurable.
2. WAN identity (IP, gateway, DNS, DDNS hostname): hidden unless `ASUSROUTER_SHOW_WAN_ADDRESSES=true`.
3. Client and node data (MACs, LAN IPs, names, node aliases, SSIDs): shown; that is the purpose.

Logs: endpoint names, durations, counts, error codes. Never bodies.

## 9. Assumptions registry (initial)

`src/asusrouter_mcp/assumptions.py`, ids `AR-nnn`, enforced by `tests/test_assumptions.py`, verified through `HARDWARE_VALIDATION.md`:

- AR-001 `re_path=16` with empty wireless parent fields means ethernet backhaul (one unit observed).
- AR-002 A node the router reports offline while its port link is up or clients are attached under it is alive with its management services down (observed once, alongside blank port labels and every TCP port closed on the node).
- AR-003 `wl{n}_nband` gives the true band (1 = 5 GHz, 2 = 2.4 GHz, 4 = 6 GHz on Broadcom builds).
- AR-004 `isGN`/`sdn_idx` identify guest-network clients; the connection-key suffix does not.
- AR-005 An API session coexists with web UI and app sessions from any IP, in both directions.
- AR-006 The router regenerates its certificate on firmware update (so the pin needs refreshing).
- AR-007 `newfwver` on a node and `detect_firmware.asp` agree on update availability.

## 10. Testing

- Fixtures: sanitised from the phase 0 captures as two sets, `healthy` and `stale_node`, by `scripts/sanitise_capture.py` (consistent MAC and IP mapping across files, placeholders for names, SSIDs, aliases, serials; secrets removed). Both sets cover every v1 endpoint, including `get_port_status.cgi` and `detect_firmware.asp`. The raw captures live outside the repo in a private (0700) directory, already stripped of secret values, and the script takes that directory as an argument. The builder runs the script and reads its output; the fixture lint test gates it, and the owner reviews the fixtures in the PR. Raw captures never enter the repo and are deleted once the fixtures are merged.
- A third set, `hook_fallback`, is synthetic: `healthy` with a stub for `update_clients.asp` and its client records as the `get_clientlist` hook's answer (AR-016). A test holds it to `healthy`.
- A fixture lint test fails on any MAC outside `AA:BB:CC:00:00:xx`, any IPv4 outside `192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`, and any secret-shaped key.
- Parser and payload tests over both fixture sets; the stale-node evidence must fire on `stale_node` and stay empty on `healthy`.
- Contract tests: JSON schema of every tool output snapshotted; a diff fails until the snapshot is updated deliberately.
- Client tests against a local aiohttp fake router with a fake clock: login, token, expiry and single re-login, each error code, lockout wait, back-off schedule, login rate cap.
- Safety tests: every request the client can build is in the allowlist; no write method exists; no allowlisted nvram key matches the deny rule; secrets in a crafted response are stripped; WAN addresses hidden by default.
- TLS tests against a local self-signed server: right pin connects, wrong pin fails in the handshake, no HTTP fallback.
- Sim mode (`mcp-server-asusrouter sim`) serves the fixtures; CI's wheel smoke and Alpine smoke tests run against it.
- CI never talks to a real router. Hardware is covered only by `HARDWARE_VALIDATION.md`.

## 11. v2 writes (released, off by default)

Released by the owner on 2026-12-29, after the v1 hardware pass. The framework below is built (`writes.py`, `confirm.py`, issue #14). Each tool in the table is its own issue (#15 to #19) and exists once `write_tools/` has its module. Writes have their own hardware checklist, `HARDWARE_VALIDATION_WRITES.md`.

Gates:

- `ASUSROUTER_ENABLE_WRITES=true` registers the write tools and builds the client's write paths; without it neither exists.
- `ASUSROUTER_ENABLE_DISRUPTIVE=true` additionally for reboots.
- Every write is preview then confirm. A call without `confirm_token` does a fresh (uncached) read and returns the current state, the exact change, its effect, and a single-use token valid 2 minutes, bound to the tool, its arguments, and a hash of the state it saw. The confirming call re-reads; if the state changed it refuses and returns a new preview. After applying, it reads back and reports whether the change took effect.

Tools and tiers:

| Tool | Tier |
|---|---|
| block or unblock a client (internet access) | `everyday` |
| guest network on or off | `everyday` |
| LEDs on or off | `everyday` |
| port forward add or remove | `costly` (exposes LAN services) |
| reboot the router; reboot one AiMesh node | `power-off`, needs the disruptive flag |

Each write is one named action with a fixed parameter template on `apply.cgi` or `applyapp.cgi`. There is no generic nvram set and no free-form `rc_service`. Firmware flash, factory reset, AiMesh rebuild or node removal, and admin credential change have no code path; a test asserts their action names and services appear nowhere in the package. Reboots are manual only; no scheduler and no auto-heal live in this server.

Open question for the v2 hardware pass: whether the router's node-reboot action reaches a node in the stale state (its sync port 7788 was closed when stuck).

## 12. Deployment

As the siblings: `deploy/alpine/` with `install.sh` (never overwrites existing env or data), `run.sh`, an OpenRC `initd` using supervise-daemon, `env.example`, `smoke-test.sh`, and `commit.sh` from shared. The README documents the cloudflared ingress route and the Cloudflare Access application for `/asusrouter/mcp`. A separate host runbook (not in this repo) covers the owner's own install, starting with confirming port 8709 is free.

## 13. Left to the builder

- Exact nvram key lists (from the library's maps, minus the deny rule).
- Module boundaries inside the layout above, if a different split is clearly better.
- Jitter amount, login bucket size, and the exact snapshot format.
- Sim profile shape, following `mcp-server-webos`.
- Shared modules: all are synced, including `feedback.py`, but no feedback tool is registered in v1 (the local siblings register none).
- Wording of messages, capabilities, and limitations.
