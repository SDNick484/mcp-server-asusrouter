# mcp-server-asusrouter

An [MCP](https://modelcontextprotocol.io) server, read-only by default, for a stock ASUSWRT router and its AiMesh nodes. It answers
the questions you would otherwise click through the router's web UI for:

- Who is on the network, and where are they attached (which node, which band, wired or wireless)?
- Is the mesh healthy, or is a node stuck?
- What is the WAN doing?
- How are the radios and guest networks set?
- Is firmware current, on the router and on every node?

Out of the box it never writes: there is no write tool, and the client has no method that changes the router. The owner
can switch on [write tools](#write-tools), each one a named change that is previewed, confirmed, and read back. Some
things have no code path whatever is switched on: see [What it will never do](#what-it-will-never-do) and
[docs/OUT_OF_SCOPE.md](docs/OUT_OF_SCOPE.md).

Status: version 0.1.0, the first release. What it knows about the router comes from one read-only capture of one pair
of devices, replayed through a simulator, and from a first hardware pass on that same pair (2026-12-04), which
confirmed five of the router behaviours it relies on. The others are still
[unconfirmed on hardware](#what-is-not-yet-confirmed); the [hardware checklist](HARDWARE_VALIDATION.md), and a
[separate one for writes](HARDWARE_VALIDATION_WRITES.md), have a step for each and record what each run saw.

## Contents

- [Prerequisites](#prerequisites) and [tested hardware](#tested-hardware)
- [Install](#install)
- [Configuration](#configuration)
- [Get the fingerprint, and pin it](#get-the-fingerprint-and-pin-it)
- [Use it](#use-it): stdio, or HTTP behind Cloudflare Access
- [Tools](#tools)
- [Write tools](#write-tools), off by default
- [Try it without a router](#try-it-without-a-router)
- [Safety model](#safety-model)
- [Known limits](#known-limits)
- [What is not yet confirmed](#what-is-not-yet-confirmed)
- [What it will never do](#what-it-will-never-do)
- [Deploy](#deploy)

## Prerequisites

- A router running **stock ASUSWRT** firmware, with its AiMesh nodes if you have any. Other firmware (Asuswrt-Merlin,
  OpenWrt) has not been tried.
- The router's **web UI served over HTTPS**. In the web UI this is under Administration, System, Local Access Config
  (the menu names move a little between firmware builds): set the authentication method to HTTPS, or to both, and note
  the HTTPS port (8443 by default). The server refuses plain HTTP unless you opt in.
- An **admin account** for the router. Stock firmware offers no read-only account, so the account the server logs in
  with can change the router even though the server, by default, never does. Keep the credentials in an env file readable only by
  the service user.
- **Python 3.12 or newer** (CI runs 3.12, 3.13, and 3.14), on any OS for stdio use. The Alpine install and the
  container are for always-on use.
- Network access from where the server runs to the router's HTTPS port, and nothing else. The server makes no other
  outbound connections.

### Tested hardware

| Role | Model | Firmware | Link |
|---|---|---|---|
| Router | ZenWiFi BT8 | 3.0.0.6.102.58601 | WAN (DHCP) |
| AiMesh node | ZenWiFi BD5 | 3.0.0.6.102_58395 | Ethernet backhaul |

This is the pair the read-only capture was taken from, and the two sanitised fixture sets (`healthy`, and
`stale_node` with the node stuck) are made from it. A third set, `hook_fallback`, is synthetic. The server has run against this pair once, read-only, in the
hardware pass of 2026-12-04, which compared the six tools with the router's web UI
([what it saw](HARDWARE_VALIDATION.md#results)). Other models, wireless backhaul, daisy-chained nodes, and a router with no
nodes are untried, and the [table of unconfirmed behaviour](#what-is-not-yet-confirmed) says what still rests on the
capture alone.

## Install

In a virtual environment, on Linux or macOS:

```sh
python3 -m venv ~/.venvs/asusrouter && . ~/.venvs/asusrouter/bin/activate
pip install mcp-server-asusrouter
mcp-server-asusrouter --version
```

On Windows 11, in PowerShell (the Start menu, then "PowerShell"; run it as yourself, not as administrator):

```powershell
py -3 -m venv $HOME\.venvs\asusrouter
& $HOME\.venvs\asusrouter\Scripts\pip install mcp-server-asusrouter
& $HOME\.venvs\asusrouter\Scripts\mcp-server-asusrouter --version
```

For the newest code instead, install `git+https://github.com/SDNick484/mcp-server-asusrouter`. Upgrading is the same
command with `--upgrade`; every release bumps the version, because pip treats a same-version install as already
satisfied.

For an always-on server, the primary deploy is an OpenRC service on Alpine, set up by one script that never overwrites
your env file:

```sh
# as root on the Alpine host, from a checkout of this repository
sh deploy/alpine/install.sh
vim /etc/mcp-server-asusrouter/env         # the router's address, login, and pin (see below)
# doctor reads its settings from the environment, so load the env file the way the service does
su -s /bin/sh mcp-asusrouter -c 'set -a; . /etc/mcp-server-asusrouter/env; set +a; /opt/mcp-server-asusrouter/venv/bin/python -m asusrouter_mcp doctor'
rc-update add mcp-server-asusrouter default && rc-service mcp-server-asusrouter start
```

That puts the code in `/opt/mcp-server-asusrouter`, the settings in `/etc/mcp-server-asusrouter/env` (mode 0640, group
`mcp-asusrouter`), the service user's home in `/var/lib/mcp-server-asusrouter` (v1 keeps nothing there), and the log
in `/var/log/mcp-server-asusrouter/server.log`. Re-running it upgrades the code and leaves the env file and the data
alone. Release mode and the container are covered under [Deploy](#deploy).

## Configuration

Settings come from the environment. The Alpine service reads them from `/etc/mcp-server-asusrouter/env`
(`deploy/alpine/env.example` is the annotated template). Missing or malformed required settings do not stop the server:
it starts, and every tool answers `not_configured` and names the variables (never their values).

| Variable | Default | What it does |
|---|---|---|
| `ASUSROUTER_HOST` | required | The router's hostname or address. For an AiMesh system, the main router. |
| `ASUSROUTER_USERNAME` | required | The admin login. |
| `ASUSROUTER_PASSWORD` | required | The admin password. Never logged, never in an error, and kept out of `repr`. |
| `ASUSROUTER_PORT` | `8443` | The router's HTTPS port. |
| `ASUSROUTER_TLS_SHA256` | required unless plain HTTP is allowed | The SHA-256 of the router's certificate, hex with or without colons. Get it with [`doctor`](#get-the-fingerprint-and-pin-it). |
| `ASUSROUTER_ALLOW_INSECURE_HTTP` | `false` | Talk to the router over plain HTTP instead of pinned HTTPS. The login then crosses the network unencrypted; `asusrouter_get_status` warns (`insecure_http`) while it is on. |
| `ASUSROUTER_SHOW_WAN_ADDRESSES` | `false` | Show the WAN IP, gateway, and DNS in `asusrouter_get_wan`. Off, the tool says only whether an address is held. |
| `ASUSROUTER_SYSTEM_LABEL` | `default` | A stable name for this router system, carried in every payload as `system`. For a second router, run a second instance. |
| `ASUSROUTER_DEBUG` | off | Debug logging to stderr (same as `--debug`). |
| `ASUSROUTER_LOG_UNREDACTED` | off | Show addresses and MACs in logs (same as `--no-redact`). Secrets stay hidden regardless. |
| `ASUSROUTER_ENABLE_WRITES` | `false` | Register the [write tools](#write-tools) and build the client's write path. Off, neither exists. |
| `ASUSROUTER_ENABLE_DISRUPTIVE` | `false` | Also register the write tools that reboot something. Does nothing without `ASUSROUTER_ENABLE_WRITES`. |
| `MCP_HTTP_BIND` | `127.0.0.1` | HTTP transport: the address to listen on. |
| `MCP_HTTP_PORT` | `8709` | HTTP transport: the port. |
| `MCP_HTTP_PATH` | `/asusrouter/mcp` | HTTP transport: the path. |

The Cloudflare Access settings (`MCP_PUBLIC_HOSTS`, `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`, `MCP_ALLOWED_EMAILS`,
`MCP_ALLOWED_SERVICE_TOKENS`, `MCP_AUTOMATION_TIERS`) are in [HTTP behind Cloudflare Access](#http-behind-cloudflare-access).

Commands:

```sh
mcp-server-asusrouter                    # serve over stdio (the default; same as `serve`)
mcp-server-asusrouter serve --http       # serve HTTP on 127.0.0.1:8709/asusrouter/mcp
mcp-server-asusrouter doctor [--login]   # check the config and the TLS pin; --login also tests the credentials
mcp-server-asusrouter sim [--profile healthy|stale_node|hook_fallback]   # serve a simulated router (no real one is contacted)
```

## Get the fingerprint, and pin it

The server connects to the router over HTTPS and accepts only the certificate whose SHA-256 you pinned, because a
router's own certificate is self-signed and there is no authority to check it against. `doctor` shows you the
fingerprint the router presents. It does a bare TLS handshake, sends no request and no credentials, and changes
nothing.

1. Set `ASUSROUTER_HOST` (and `ASUSROUTER_PORT` if it is not 8443), then run `mcp-server-asusrouter doctor`.
2. Check that the certificate is your router's: open the router's web UI in a browser, look at the certificate it
   presents, and compare the SHA-256 fingerprint. Do not pin whatever answered without looking.
3. Put the fingerprint in `ASUSROUTER_TLS_SHA256`, then run `doctor --login`. That logs in with the configured
   credentials and logs out again, which tells you the login works before any tool runs.

This is what `doctor` prints with no pin set (here against a throwaway local test certificate, since the output
format is the point; yours shows your router's fingerprint):

```text
Config: missing or malformed: ASUSROUTER_TLS_SHA256
TLS: the router presents SHA-256 d89456b38ad46ab237319000240285b167086b3100c30cf25dcf1f79a79a8834
     (d8:94:56:b3:8a:d4:6a:b2:37:31:90:00:24:02:85:b1:67:08:6b:31:00:c3:0c:f2:5d:cf:1f:79:a7:9a:88:34)
TLS: no pin is set. If this is your router (check the certificate in its web UI first), add:
     ASUSROUTER_TLS_SHA256=d89456b38ad46ab237319000240285b167086b3100c30cf25dcf1f79a79a8834
```

With the pin set and matching, it prints `TLS: matches ASUSROUTER_TLS_SHA256` and exits 0. Without a host it stops
after the config line, and it exits non-zero whenever anything is missing or wrong.

### Re-pin after a firmware update

The router most likely regenerates its certificate when it updates (this is [AR-006](#what-is-not-yet-confirmed), not
yet observed across an update). When the pin stops matching, every tool fails with `tls_mismatch` and the error shows the
fingerprint the router now presents. Treat that as a prompt to check, not to paste:

1. Confirm the router really did update (its web UI shows the firmware version and the update log).
2. Run `mcp-server-asusrouter doctor`, and compare the new fingerprint with the certificate in the web UI.
3. Replace `ASUSROUTER_TLS_SHA256`, restart the service, and run `doctor --login`.

A fingerprint that changes with no update, or a certificate you do not recognise, is not a reason to re-pin: it may be
someone else answering on that address.

## Use it

### Over stdio (Claude Desktop, Claude Code, any MCP client that launches servers)

The client launches the server, so the settings travel with its configuration. For Claude Code:

```sh
claude mcp add asusrouter \
  --env ASUSROUTER_HOST=router.example.com \
  --env ASUSROUTER_USERNAME=admin \
  --env ASUSROUTER_PASSWORD='the admin password' \
  --env ASUSROUTER_TLS_SHA256=<fingerprint from doctor> \
  -- mcp-server-asusrouter
```

For Claude Desktop, add this to its config file (macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`;
Windows 11: `%APPDATA%\Claude\claude_desktop_config.json`, which you can open from File Explorer by typing that path in
the address bar), then restart Claude Desktop. Use the full path to the executable, because a desktop app does not see
your shell's `PATH` (on Windows that is `...\.venvs\asusrouter\Scripts\mcp-server-asusrouter.exe`):

```json
{
  "mcpServers": {
    "asusrouter": {
      "command": "/home/you/.venvs/asusrouter/bin/mcp-server-asusrouter",
      "env": {
        "ASUSROUTER_HOST": "router.example.com",
        "ASUSROUTER_USERNAME": "admin",
        "ASUSROUTER_PASSWORD": "the admin password",
        "ASUSROUTER_TLS_SHA256": "<fingerprint from doctor>"
      }
    }
  }
}
```

The config file then holds the router's admin password: keep it private. Logs go to stderr, never stdout (stdout is the
transport).

### HTTP behind Cloudflare Access

To share one always-on server between Claude Code, Claude Desktop, and the mobile app, run it as a service and put a
Cloudflare Tunnel with Cloudflare Access in front, as the sibling servers do. Claude's connectors reach it from the
internet, so the URL is public; Access is what keeps it yours.

```sh
mcp-server-asusrouter serve --http        # 127.0.0.1:8709, path /asusrouter/mcp
```

| Flag | Variable | Default |
|---|---|---|
| `--bind` | `MCP_HTTP_BIND` | `127.0.0.1` |
| `--port` | `MCP_HTTP_PORT` | `8709` |
| `--path` | `MCP_HTTP_PATH` | `/asusrouter/mcp` |
| `--public-host` | `MCP_PUBLIC_HOSTS` | none: only loopback Host headers pass, so Cloudflare's requests get 421 until you set it |
| | `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD` | none: no Access checks, so the server serves this machine only |
| | `MCP_ALLOWED_EMAILS` | anyone Access lets in |
| | `MCP_ALLOWED_SERVICE_TOKENS` | none: every Access service token gets 403 |
| | `MCP_AUTOMATION_TIERS` | `read,power-off` |

With Access configured, every request needs a valid `Cf-Access-Jwt-Assertion` (checked for signature, audience,
issuer, and expiry); anything else gets a plain 403. The server refuses to start on a non-loopback address without
Access unless you pass `--insecure-no-auth`, which is for a trusted LAN test only. `GET /healthz` and
`GET /asusrouter/mcp/healthz` (the one a tunnel that routes only the MCP path reaches) answer without auth, with the
commit the install script stamped.

Because the JWT is checked on every request, a request that reaches the port without passing through Access (from the
LAN, say) gets a 403 too.

#### What each caller may do

A person (an Access login with an email) and a local caller (stdio, or HTTP without Access) may use every tool. An
automated caller is an Access service token, and it gets in only if its client ID (for example `token-1.access`) is
listed in `MCP_ALLOWED_SERVICE_TOKENS`; any other service token gets 403. It may then use only the tiers in
`MCP_AUTOMATION_TIERS`. The six read tools are tier `read`, which is in the default, so a listed service token can use
all six (this is how an inventory or monitoring tool polls the server). The [write tools](#write-tools) have other
tiers. The default also contains `power-off`, the tier for reboots: before you set `ASUSROUTER_ENABLE_DISRUPTIVE=true` on
a server that admits a service token, set `MCP_AUTOMATION_TIERS=read`, or that token may reboot too.

#### Setting it up

1. **An Access application** for the hostname (for example `mcp.example.com`), with a policy that allows your email
   and Managed OAuth turned on, so Claude's sign-in works. Copy the application's Audience (AUD) tag and your team
   domain. Do this first, so the URL is never public without it.
2. **A route on the tunnel**, from `deploy/cloudflared/ingress.example.yml`: hostname `mcp.example.com`, path
   `^/asusrouter/mcp`, service `http://127.0.0.1:8709`. Leave the Host header override unset: the server checks the
   public Host. If cloudflared runs in a Docker container, `127.0.0.1` is the container: use the host's address in
   the route and set `MCP_HTTP_BIND` to the same address (or keep cloudflared in host network mode).
3. **The env file** (`/etc/mcp-server-asusrouter/env`), then `rc-service mcp-server-asusrouter restart`:

   ```sh
   MCP_PUBLIC_HOSTS=mcp.example.com
   CF_ACCESS_TEAM_DOMAIN=<team>.cloudflareaccess.com
   CF_ACCESS_AUD=<the AUD tag from step 1>
   MCP_ALLOWED_EMAILS=<the email you sign in to Access with>
   ```

4. **Test**, then add `https://mcp.example.com/asusrouter/mcp` as a custom connector in Claude (or
   `claude mcp add --transport http asusrouter <url>` for Claude Code):

   ```sh
   curl -s http://127.0.0.1:8709/healthz                       # {"status": "ok", "commit": ...}
   curl -s https://mcp.example.com/asusrouter/mcp/healthz      # the same, through the tunnel
   ```

If a connection fails, watch `tail -n 0 -f /var/log/mcp-server-asusrouter/server.log` while you retry. A 421 means
`MCP_PUBLIC_HOSTS` is not set; a 502 from the tunnel means the route's address is not where the server listens; a
`Denied ...` line says which Access check failed (the audience, the issuer, the email list, or an unlisted service
token).

## Tools

Six read-only tools, always there. Call `asusrouter_get_status` first. Every payload carries `system` (the label), `generated_at`,
and `stale`; when the router could not be read and the last good answer is served instead, `stale` is true with
`age_seconds` and `stale_reason`. MACs are uppercase with colons. A field the router does not report is `null`, never a
guess.

The examples below are real output from the simulator (`mcp-server-asusrouter sim`, serving the sanitised fixtures),
called over stdio. Long lists are cut, and each cut says so. The simulator speaks plain HTTP on loopback, so these
statuses carry the `insecure_http` warning that a real, pinned setup does not.

### asusrouter_get_status

Router model, firmware, uptime, CPU and RAM use, whether the WAN is up, how many AiMesh nodes are `online`, `stale`,
or `offline`, client counts (wired, and wireless by band), `warnings`, and `capabilities` and `limitations`. Warning
codes: `stale_node`, `node_offline`, `firmware_update`, `wan_down`, `insecure_http`, `data_stale`.

On the `healthy` profile (the node has an update waiting, hence the `firmware_update` warning):

```json
{
  "system": "default",
  "generated_at": "2026-12-04T07:38:13Z",
  "stale": false,
  "status": "ok",
  "problems": [],
  "model": "ZenWiFi BT8",
  "firmware": "3.0.0.6.102_58601-gbeaed27_514-g99923_M7EE",
  "uptime_seconds": 2898477,
  "cpu_percent": 31.0,
  "ram_percent": 57.5,
  "wan_up": true,
  "nodes": {
    "online": 1,
    "stale": 0,
    "offline": 0
  },
  "clients": {
    "online": 52,
    "wired": 21,
    "wireless": {
      "2.4GHz": 24,
      "5GHz": 5,
      "6GHz": 1
    }
  },
  "warnings": [
    {
      "code": "firmware_update",
      "message": "A firmware update is available for node node-1 (AA:BB:CC:00:00:02): 3.0.0.6.102_58395-g61d1716_553-g86403_Q7PA to 3.0.0.6.102_58396-g6c64ce0_553-g86403."
    },
    {
      "code": "insecure_http",
      "message": "The router is read over plain HTTP: credentials and data cross the network unprotected."
    }
  ],
  "capabilities": [
    "clients",
    "topology",
    "wan",
    "wifi",
    "firmware"
  ],
  "limitations": [
    "read-only: nothing here changes the router",
    "cpu_percent is the share of CPU time used since the router booted (the router reports running totals), not the current load",
    "clients behind an unmanaged switch are credited to the router, which is where the router sees them",
    "clients.online counts the clients whose own record says online; AiMesh nodes, and devices the router has no record of, are not counted",
    "a node is stale when the router reports it offline yet it shows signs of life; whether that matches the real fault is not yet checked on hardware",
    "WAN addresses are hidden (set ASUSROUTER_SHOW_WAN_ADDRESSES=true to show them)"
  ]
}
```

On the `stale_node` profile, the router reports the node offline while it is plainly alive. Only `nodes` and
`warnings` are shown; the other keys are as above:

```json
{
  "nodes": {
    "online": 0,
    "stale": 1,
    "offline": 0
  },
  "warnings": [
    {
      "code": "stale_node",
      "message": "The router reports node node-1 (AA:BB:CC:00:00:02) offline, but it shows signs of life (port_link_up, clients_attached, port_labels_blank). Its management services may be stuck."
    },
    {
      "code": "insecure_http",
      "message": "The router is read over plain HTTP: credentials and data cross the network unprotected."
    }
  ]
}
```

Unconfigured, it still answers (as a result, not an error), so you can see what is missing:

```json
{
  "system": "default",
  "generated_at": "2026-12-04T07:38:41Z",
  "stale": false,
  "status": "not_configured",
  "problems": [
    "ASUSROUTER_HOST",
    "ASUSROUTER_USERNAME",
    "ASUSROUTER_PASSWORD",
    "ASUSROUTER_TLS_SHA256"
  ],
  "hint": "Set these environment variables: ASUSROUTER_HOST, ASUSROUTER_USERNAME, ASUSROUTER_PASSWORD, ASUSROUTER_TLS_SHA256"
}
```

Every other tool is an error in that state: `not_configured: Not configured: set ASUSROUTER_HOST, ...`.

### asusrouter_list_clients

Who is on the network and where they are attached. Arguments, all optional:

| Argument | Meaning |
|---|---|
| `node` | Only clients attached to this node: its MAC or its label. |
| `connection` | `wired`, `wireless`, `2.4GHz`, `5GHz`, or `6GHz`. |
| `online` | `true` (the default) for connected clients, `false` for offline ones, `null` for all, including any the router has no record of (`online: null`). |
| `query` | Case-insensitive text to find in a name, nickname, vendor, IP, or MAC. |

Each row has the name and where it came from (`name_source`: `nickname`, `dhcp`, `vendor`, or `mac`), the router's
own nickname, DHCP name, and vendor fields, the node it is attached to, the band, whether it is a guest, and for
wireless clients the signal and time connected. The name is the nickname, then the DHCP name unless it only repeats
the vendor, then the vendor, then the MAC. Offline clients have no node or band. The `healthy` profile has 52 clients;
three rows are shown (a guest on 2.4 GHz, a 6 GHz client with no vendor, and a wired client), and 49 are cut:

```json
{
  "system": "default",
  "generated_at": "2026-12-04T07:38:13Z",
  "stale": false,
  "count": 52,
  "clients": [
    {
      "mac": "AA:BB:CC:00:00:25",
      "ip": "192.0.2.60",
      "name": "client-33",
      "name_source": "dhcp",
      "nickname": null,
      "dhcp_name": "client-33",
      "vendor": "Vendor 23",
      "device_type": "0",
      "online": true,
      "connection": "wireless",
      "band": "2.4GHz",
      "node_mac": "AA:BB:CC:00:00:01",
      "node_label": "AA:BB:CC:00:00:01",
      "guest": true,
      "rssi": -48,
      "rx_rate": 54.0,
      "tx_rate": 72.0,
      "connected_seconds": 556771
    },
    {
      "mac": "AA:BB:CC:00:00:14",
      "ip": "192.0.2.23",
      "name": "client-18",
      "name_source": "dhcp",
      "nickname": null,
      "dhcp_name": "client-18",
      "vendor": null,
      "device_type": "6",
      "online": true,
      "connection": "wireless",
      "band": "6GHz",
      "node_mac": "AA:BB:CC:00:00:01",
      "node_label": "AA:BB:CC:00:00:01",
      "guest": false,
      "rssi": -82,
      "rx_rate": 432.0,
      "tx_rate": 864.0,
      "connected_seconds": 6864
    },
    {
      "mac": "AA:BB:CC:00:00:18",
      "ip": "192.0.2.55",
      "name": "client-20",
      "name_source": "nickname",
      "nickname": "client-20",
      "dhcp_name": "client-20",
      "vendor": "Vendor 14",
      "device_type": "0",
      "online": true,
      "connection": "wired",
      "band": null,
      "node_mac": "AA:BB:CC:00:00:01",
      "node_label": "AA:BB:CC:00:00:01",
      "guest": false,
      "rssi": null,
      "rx_rate": null,
      "tx_rate": null,
      "connected_seconds": null
    }
  ]
}
```

### asusrouter_get_topology

The router and each AiMesh node: `state` (`online`, `stale`, or `offline`) with `state_evidence`, `backhaul`, ports with
link state and rate, and client counts. The router comes first. A node is `stale` when the router reports it offline
but a port link is up on it or clients are attached under it: it is probably alive with its management services
stuck. A node the router reports offline with no sign of life is `offline`, never `stale`. Blank port labels are
recorded as evidence but never make a node stale on their own.

This is the `stale_node` profile, which is where the evidence shows (the router's three other ports are cut):

```json
{
  "system": "default",
  "generated_at": "2026-12-04T07:38:14Z",
  "stale": false,
  "nodes": [
    {
      "mac": "AA:BB:CC:00:00:01",
      "label": "AA:BB:CC:00:00:01",
      "model": "ZenWiFi BT8",
      "firmware": "3.0.0.6.102_58601-gbeaed27_514-g99923_M7EE",
      "role": "router",
      "router_reports_online": true,
      "state": "online",
      "state_evidence": [],
      "backhaul": null,
      "re_path": "0",
      "backhaul_rssi_dbm": null,
      "backhaul_link_rate_mbps": null,
      "backhaul_parent": null,
      "ports": [
        {
          "port": "W0",
          "label": "2.5G WAN",
          "up": true,
          "link_rate_mbps": 2500
        },
        {
          "port": "L1",
          "label": "LAN1",
          "up": true,
          "link_rate_mbps": 1000
        }
      ],
      "client_counts": {
        "wired": 26,
        "wireless": {
          "2.4GHz": 18,
          "5GHz": 3,
          "6GHz": 1
        },
        "total": 48
      }
    },
    {
      "mac": "AA:BB:CC:00:00:02",
      "label": "node-1",
      "model": "ZenWiFi BD5",
      "firmware": "3.0.0.6.102_58395-g61d1716_553-g86403_Q7PA",
      "role": "node",
      "router_reports_online": false,
      "state": "stale",
      "state_evidence": [
        "port_link_up",
        "clients_attached",
        "port_labels_blank"
      ],
      "backhaul": "unknown",
      "re_path": "0",
      "backhaul_rssi_dbm": null,
      "backhaul_link_rate_mbps": null,
      "backhaul_parent": null,
      "ports": [
        {
          "port": "W0",
          "label": null,
          "up": false,
          "link_rate_mbps": 0
        },
        {
          "port": "L1",
          "label": null,
          "up": true,
          "link_rate_mbps": 1000
        }
      ],
      "client_counts": {
        "wired": 0,
        "wireless": {
          "2.4GHz": 3,
          "5GHz": 2,
          "6GHz": 0
        },
        "total": 5
      }
    }
  ],
  "clients_on_no_listed_node": 0
}
```

`client_counts` are the online clients on each node. Their totals, plus `clients_on_no_listed_node` (clients on a node
the list does not name, for instance one just removed), add up to `clients.online` in `asusrouter_get_status`.

`backhaul` is read from the router's `re_path`: `ethernet` (1, 16, 32, or 64), `2.4GHz` (2), `5GHz` (4, 6, 8, or 10),
`6GHz` (128), or `mlo` (512). Any other value is `unknown`, and so is a node whose parent fields contradict its
`re_path` ([AR-015](#what-is-not-yet-confirmed)). `re_path` is the raw value it was read from. For a wireless
backhaul `backhaul_rssi_dbm` is the node's uplink signal; for an ethernet one `backhaul_link_rate_mbps` is the cable's
rate; `backhaul_parent` is the MAC of the node it connects to. Each is `null` for the router, for the other kind of
backhaul, and whenever the router does not say. For the stuck node above everything is `unknown` or `null`: when the
router stops reporting, so does the server. A healthy wired node reads like this (the router's row is unchanged):

```json
{
  "mac": "AA:BB:CC:00:00:02",
  "label": "node-1",
  "role": "node",
  "state": "online",
  "backhaul": "ethernet",
  "re_path": "16",
  "backhaul_rssi_dbm": null,
  "backhaul_link_rate_mbps": 1000,
  "backhaul_parent": "AA:BB:CC:00:00:01"
}
```

### asusrouter_get_wan

Link and internet state, why the WAN is down, connection type (`dhcp`, `static`, `pppoe`, `pptp`, or `unknown`), the
WAN unit in use, the router's uptime, and whether an address is held. `state` is the unit's own state
(`initializing`, `connecting`, `connected`, `disconnected`, `stopped`, `disabled`, `stopping`, or `unknown`),
`stop_reason` is the router's reason it is not connected (`none`, `ppp_no_response`, `ppp_authentication_failed`,
`dhcp_deconfigured`, `invalid_ip_address`, `manual`, `system_error`, `ip_and_gateway_conflict`, `meter_limit`,
`pin_code_error`, `ppp_lack_of_activity`, `data_limit`, `usb_scan`, or `unknown`), and `no_physical_link` is `true`
when the unit reports no cable link. A number the server has no name for is `unknown`, and a value the router does not
report is `null`. `internet_up` is the router's internet check, and it is `false` when the unit in use says it is down
even if that check still says up, because the check can be stale; the status tool's `wan_up` follows the same rule
([AR-017](#what-is-not-yet-confirmed)). `ip`, `gateway`, and `dns` appear only with
`ASUSROUTER_SHOW_WAN_ADDRESSES=true`.

```json
{
  "system": "default",
  "generated_at": "2026-12-04T07:38:13Z",
  "stale": false,
  "link_up": true,
  "internet_up": true,
  "connection_type": "dhcp",
  "wan_unit": 0,
  "state": "connected",
  "stop_reason": "none",
  "no_physical_link": false,
  "uptime_seconds": 2898477,
  "address_present": true
}
```

### asusrouter_get_wifi

Per radio: interface, band (from the router's `nband`, never from the interface name or position), enabled, SSID,
hidden, channel, width, security mode, and client count. Then the guest networks: slot, band, enabled, SSID, LAN access,
and expiry. Never a password or key. On an AiMesh router the radio's base network is the hidden backhaul network, so
`ssid` is that and `fronthaul_ssid` is the name your devices see ([AR-013](#what-is-not-yet-confirmed)). `width` is the
router's own code, not megahertz, and `channel` is `null` when set to auto. Two of the six guest slots are shown (four cut):

```json
{
  "system": "default",
  "generated_at": "2026-12-04T07:38:13Z",
  "stale": false,
  "radios": [
    {
      "interface": "ra0",
      "band": "2.4GHz",
      "enabled": true,
      "ssid": "example-ssid-9",
      "hidden": true,
      "fronthaul_ssid": "example-ssid-1",
      "channel": 6,
      "width": "2",
      "security": "psk2sae",
      "clients": 23
    },
    {
      "interface": "rai0",
      "band": "5GHz",
      "enabled": true,
      "ssid": "example-ssid-9",
      "hidden": true,
      "fronthaul_ssid": "example-ssid-4",
      "channel": 149,
      "width": "1",
      "security": "psk2sae",
      "clients": 6
    },
    {
      "interface": "rax0",
      "band": "6GHz",
      "enabled": true,
      "ssid": "example-ssid-9",
      "hidden": true,
      "fronthaul_ssid": "example-ssid-6",
      "channel": null,
      "width": "1",
      "security": "sae",
      "clients": 1
    }
  ],
  "guest_networks": [
    {
      "index": 2,
      "band": "2.4GHz",
      "enabled": true,
      "ssid": "example-ssid-2",
      "lan_access": false,
      "expires": null
    },
    {
      "index": 3,
      "band": "2.4GHz",
      "enabled": false,
      "ssid": "example-ssid-3",
      "lan_access": false,
      "expires": null
    }
  ]
}
```

### asusrouter_get_firmware

Per node, the router first: model, current version, `update_available`, and `latest` when there is a newer build. Then
`last_check_state` (`no_update`, `update_available`, `update_required`, or `checking`), which is the router's own last
check. It never asks the router to check: that is a write. Results are cached for up to an hour.

```json
{
  "system": "default",
  "generated_at": "2026-12-04T07:38:13Z",
  "stale": false,
  "nodes": [
    {
      "mac": "AA:BB:CC:00:00:01",
      "label": "AA:BB:CC:00:00:01",
      "model": "ZenWiFi BT8",
      "current": "3.0.0.6.102_58601-gbeaed27_514-g99923_M7EE",
      "update_available": false,
      "latest": null
    },
    {
      "mac": "AA:BB:CC:00:00:02",
      "label": "node-1",
      "model": "ZenWiFi BD5",
      "current": "3.0.0.6.102_58395-g61d1716_553-g86403_Q7PA",
      "update_available": true,
      "latest": "3.0.0.6.102_58396-g6c64ce0_553-g86403"
    }
  ],
  "last_check_state": "no_update"
}
```

`update_available` is `null` when the router does not say. That is the case for a node it reports offline, because a
stuck node stops reporting a newer version and its silence is not "up to date". The `stale_node` profile, with the
router's row cut:

```json
{
  "nodes": [
    {
      "mac": "AA:BB:CC:00:00:02",
      "label": "node-1",
      "model": "ZenWiFi BD5",
      "current": "3.0.0.6.102_58395-g61d1716_553-g86403_Q7PA",
      "update_available": null,
      "latest": null
    }
  ],
  "last_check_state": "no_update"
}
```

### Errors

Errors are one line, led by a stable code: `not_configured`, `unreachable`, `tls_mismatch`, `credentials_refused`,
`locked_out` (with seconds), `captcha_required`, `reset_required`, `parse_failed` (with the endpoint), `backing_off`
(with seconds), and `not_allowed`. They carry no response body, credential, or token. Where the router was reached
before, a read tool serves the last good answer marked `stale` instead of failing. The [write tools](#write-tools) have
a few codes more, and never answer from old data.

## Write tools

Off by default. Without `ASUSROUTER_ENABLE_WRITES=true` no write tool is listed and the client has no write method. With
it, the tools in this table are listed after the six above; the ones marked as a reboot also need
`ASUSROUTER_ENABLE_DISRUPTIVE=true`. Restart the server after changing either.

Nothing about writing has been [confirmed on hardware](#what-is-not-yet-confirmed) yet. The
[write checklist](HARDWARE_VALIDATION_WRITES.md) is how it will be.

The table has one row for each write tool that exists. A change without a row is not built. The design plans five: a
client's internet access, guest networks, LEDs, port forwards, and reboots.

| Tool | What it changes | Tier | Reboot |
|---|---|---|---|
| `asusrouter_set_client_block` | One client's internet access, blocked or not | `everyday` | no |
| `asusrouter_set_guest_network` | Switches an existing guest network on or off. The radios restart. | `everyday` | no |
| `asusrouter_set_leds` | The router's LEDs, on or off | `everyday` | no |
| `asusrouter_set_port_forward` | Adds or removes one port forwarding rule, so it opens or closes a LAN service to the internet. | `costly` | no |
| `asusrouter_reboot` | Restarts the router, or one AiMesh node | `power-off` | yes |

Every write tool works the same way:

1. **Preview.** Called without `confirm_token`, it changes nothing. It reads the router afresh, never from the cache, and
   answers `status: "preview"` with the `current` state, the `changes` it would make, their `effect`, the exact `request`
   it would send, and a `confirm_token`.
2. **Confirm.** Called again with the same arguments and that token, it reads the router once more. If anything the
   preview was based on is different, it changes nothing and answers `state_changed` with a new preview and a new token.
   Otherwise it sends the change, once.
3. **Read back.** It then reads the setting again, for up to 10 seconds, and answers what it found.

| `status` | What happened |
|---|---|
| `preview` | Nothing yet. |
| `no_change` | Nothing: the router already is as asked. |
| `state_changed` | Nothing: the state moved since the preview. This is a new one. |
| `applied` | The change was sent, and the router reports the new state. |
| `not_applied` | The change was sent, and the router still reports the old state. It refused it, or needs longer. |
| `unconfirmed` | The change was sent, and the state could not be read back. Look before repeating it. |

A token works once, for two minutes, for the tool and arguments it was issued for, and is forgotten when the server
restarts. Anything else is refused, and nothing is sent: `confirm_token_used`, `confirm_token_expired`,
`confirm_token_mismatch`, or `confirm_token_unknown`. `write_refused` is a tool declining a change and saying why, and
`writes_disabled` means that writes are off. An error always means that this call changed nothing; once a change may have
been sent, the answer is one of the statuses above. The simulator (`sim`) has no write tools.

<!-- Each write tool adds "### <tool name>" under its own comment: what it changes, its arguments, and an example. -->

<!-- block or unblock a client -->

### asusrouter_set_client_block

Cuts off one client's internet access, or gives it back. The client is meant to stay on the Wi-Fi or the cable and
keep reaching the LAN. Arguments: `mac` (from `asusrouter_list_clients`; dashes and lower case are fine), `blocked` (`true` or
`false`), and `confirm_token`.

It works on the router's parental control rules and changes only the named client's entry. Every other entry is sent back as it was read. The preview shows the clients that are blocked now,
whether parental control and the block-all switch are on, and the whole lists it will send. It refuses when:

- the client has a schedule, or a rule of a kind it does not know (change it in the web UI);
- parental control is off and other clients have rules that switching it on would start to enforce. With no such rule, a
  block switches it on and the preview says so;
- the router's lists cannot be read, or cannot be sent back unchanged (a name with an apostrophe, say), or are full;
- the MAC is the router or an AiMesh node, or is neither in the client list nor in the rules.

An unblock keeps the entry, switched off. A new entry is named after the MAC. A block is by MAC address, so a device
that changes its (private) MAC is a different client. What the router does with all of this is
[not yet confirmed](#what-is-not-yet-confirmed) (AR-020).

```json
{"status": "preview", "current": {"client": "AA:BB:CC:00:00:56", "name": "client-75", "internet_access": "allowed",
 "blocked_clients": [], "parental_control": "on", "block_all": "off"},
 "changes": [{"setting": "internet access of AA:BB:CC:00:00:56", "before": "allowed", "after": "blocked"}]}
```

<!-- guest network on or off -->

### asusrouter_set_guest_network

Switches a guest network that already exists on or off, on all its bands. `ssid` is its name, exactly as
[`asusrouter_get_wifi`](#asusrouter_get_wifi) shows it in `guest_networks`, and `on` is `true` or `false`. It never
creates a network, and never changes a name or changes, reads, or shows a password.

**The router restarts its radios for this**, so every Wi-Fi device on every network, not only the guests, drops for a
moment. That includes the device you are asking from, if it is on Wi-Fi.

ASUSWRT keeps guest networks in one of two ways, and this tool supports one of them:

- **Network profiles**, the newer way ("Guest Network Pro"). Supported, for profiles of the router's types `Guest` and
  `LEGACY` (a guest network of the classic kind). The others (IoT, Kids, VPN, and so on) and the main network are never
  switched.
- **Separate settings per band**, on older firmware. Refused, because no such router was there to learn from.

It refuses with `write_refused`, and sends nothing, on the second kind, on a router whose answers do not say clearly
which kind it is, when no guest network or more than one has the name, and when the router's list of networks is not in
a form that can be sent back with every other entry unchanged. `request` shows that list (`sdn_rl`) as it will be sent:
an entry for each network, with its index, type, and flag. The Wi-Fi passwords are in another setting, which this tool
cannot read. How the router takes the change is [not yet confirmed](#what-is-not-yet-confirmed) (AR-022).

The network has two flags, its profile's and its access points', and is on when both are. `schedule` is `none`,
`weekly`, `one time`, or `unknown`; the tool leaves a schedule as it is. A preview:

```json
{
  "system": "default",
  "generated_at": "2026-12-29T10:00:00Z",
  "stale": false,
  "status": "preview",
  "message": "Nothing has changed yet. To make this change, call again with the same arguments and this confirm_token.",
  "current": {
    "ssid": "example-ssid-2",
    "profile": 1,
    "profile_enabled": "on",
    "access_points_enabled": "on",
    "schedule": "none"
  },
  "changes": [
    {"setting": "profile_enabled", "before": "on", "after": "off"},
    {"setting": "access_points_enabled", "before": "on", "after": "off"}
  ],
  "effect": "The guest network goes off, and every device on it is disconnected until it is on again. The router restarts its radios for this: every Wi-Fi device on every network, the main one included, drops for a moment. No other network's settings change.",
  "request": {
    "service": "restart_wireless;restart_sdn 1",
    "sdn_rl": "<0>DEFAULT>1>0>0>0>0>0>0>0>0>0>0>0>0<1>LEGACY>0>0>0>1>0>0>0>0>0>0>0>0>0",
    "apg1_enable": "0"
  },
  "confirm_token": "example-token",
  "expires_in_seconds": 120
}
```

<!-- LEDs on or off -->

### asusrouter_set_leds

Turns the router's LEDs on or off. Arguments: `on` (`true` or `false`), and `confirm_token` to make the previewed
change. It saves one setting (`led_val`) and has the router restart its LED control (`start_ctrl_led`).

**Whether this also reaches the LEDs of the AiMesh nodes, or only the router's own, is not known** (AR-024).

The state comes from two places: the saved setting (`router_setting`), and the router's own entry in the AiMesh list
(`aimesh_setting`, or `not reported`), which is all that the web UI's AiMesh page changes. `leds` is `mixed` when the two
disagree, and then either argument is offered as a change. `no_change` and `applied` mean that everything the router
reports agrees. A value that is blank or not understood is refused (`write_refused`); it reads blank for a moment after
a change. A preview, trimmed to these fields:

```json
{
  "status": "preview",
  "current": {"leds": "on", "router_setting": "on", "aimesh_setting": "on"},
  "changes": [{"setting": "leds", "before": "on", "after": "off"}],
  "effect": "Saves the router's LED setting as off and restarts its LED control. No network setting is sent. Whether this also switches the LEDs of the AiMesh nodes, or only the router's own, is not known.",
  "request": {"service": "start_ctrl_led", "led_val": "0"}
}
```

<!-- port forward add or remove -->

### asusrouter_set_port_forward

Adds or removes exactly one port forwarding rule on the primary WAN. **A rule makes a service on your network reachable
by anyone on the internet**, so read the preview's `effect`: it names the device (address, and name when the client list
has one) and the port. Being `costly`, the tool also asks you to confirm in your MCP client, on the preview and on the
confirmation; a client that cannot ask is refused.

| Argument | What it is |
|---|---|
| `action` | `add` or `remove`. |
| `external_port` | The port the internet connects to: one port (`8080`), or one range (`8000:8010`). |
| `protocol` | `TCP`, `UDP`, or `BOTH`. |
| `lan_ip` | `add` only: the device's address, inside the router's LAN subnet. |
| `internal_port` | `add` only: the device's port, when it differs from `external_port`. Not with a range. |
| `name` | `add` only: 1 to 30 letters, digits, spaces, dots, hyphens, or underscores. |

For example, `action: "add", external_port: "8080", protocol: "TCP", lan_ip: "192.0.2.21", internal_port: 80, name:
"camera"` previews the rule `camera: TCP 8080 -> 192.0.2.21:80`. A rule added this way accepts any source address.

What it refuses, sending nothing:

- an address that is outside the LAN subnet, is the router's own, or is the subnet's network or broadcast address, and
  any address when the subnet cannot be read
- a port that overlaps an existing rule on the same protocol, whatever that rule's source address
- adding while port forwarding is switched off: the tool never switches it on or off. Removing still works
- removing a port that more than one rule covers, or only a rule with another range or protocol covers
- any change when the router's rule list holds something this server cannot send back exactly as it was, such as a name
  with an apostrophe or an accented letter: edit such rules in the web UI

Every other rule goes back byte for byte. Adding a rule that is already there, or removing a port nothing forwards,
answers `no_change`. Rules of a second WAN (dual WAN load balance) are neither read nor changed. How the router stores
and applies the list is not confirmed on hardware (AR-026).

<!-- reboot the router or one node -->

### asusrouter_reboot

Restarts the router, or one AiMesh node. It exists only with both `ASUSROUTER_ENABLE_WRITES=true` and
`ASUSROUTER_ENABLE_DISRUPTIVE=true`.

**Before you set `ASUSROUTER_ENABLE_DISRUPTIVE=true`, decide who may use it.** The server does not make sure that a person
said yes. The `confirm_token` goes to whoever asked for the preview, which can be a script or a model acting alone:

- **An Access service token** listed in `MCP_ALLOWED_SERVICE_TOKENS` can preview and confirm a restart with nobody
  involved, because `MCP_AUTOMATION_TIERS` is `read,power-off` unless you set it, and this tool is `power-off`. Set
  `MCP_AUTOMATION_TIERS=read`: such a token is then refused even the preview, and keeps the six read tools. A token that
  is not listed gets a 403 either way, and none is listed by default.
- **A person's login, and a local caller** (stdio, or HTTP without Access, which with `--insecure-no-auth` is anyone who
  can reach the port) may use every tier. No setting narrows that, and the server asks nothing more. What stands between
  the model and a restart is your MCP client's own question before a tool call, so do not set this tool to always allow.

**Arguments.** `target` is `"router"`, or the MAC of one node as [`asusrouter_get_topology`](#asusrouter_get_topology) lists
it. There is no way to name several, or all. The library says that a node restart sent without a node restarts the whole
mesh, so the request cannot be built without exactly one MAC. Refused with `write_refused`: a MAC that is no node, the
router's own MAC, a node the router does not report as restartable, and either target when the router's node list does
not show which entry is the router. If the node list (or, for a node, its ports or the client list) cannot be read, there
is no preview.

**What drops.** For the router: every client, and the internet connection. For a node, `current` names them:

- `clients` are on the node itself, from a fresh client list. If one joins or leaves before you confirm, the answer is
  `state_changed` with a new preview.
- `downstream_nodes` connect through the node as the router reports it, and `downstream_clients` are on those.
- `nodes_with_unknown_uplink` may or may not connect through it: the router does not say.
- A wired device behind the node that the router lists elsewhere ([Known limits](#known-limits)) can drop without being
  named.

How long the router or a node is gone is not known. An example, for the node of the healthy fixture (cut to the parts that
differ between tools):

```json
{
  "status": "preview",
  "current": {
    "target": "node-1 (AA:BB:CC:00:00:02)",
    "state": "online",
    "clients": ["client-12 (AA:BB:CC:00:00:0F)"],
    "downstream_nodes": [],
    "downstream_clients": [],
    "nodes_with_unknown_uplink": []
  },
  "changes": [{"setting": "node", "before": "online", "after": "restarting"}],
  "request": {"device_list": "AA:BB:CC:00:00:02"}
}
```

**A confirmed call answers `unconfirmed`, never `applied`.** A restart outlasts the call, so there is no read-back, and the
router's reply to the request proves nothing. Do not send it again. Look in a few minutes instead:

- **The router:** `uptime_seconds` in `asusrouter_get_status`, with `stale` false, is shorter than the time since the
  request. Until then the server may answer from its cache (`stale` true) or say that it is backing off.
- **A node:** `asusrouter_get_topology` shows whether it is `online`. The router reports no uptime for a node, so nothing
  here can show that it restarted.

**A stuck node.** Whether the request reaches a node that is `stale` or `offline` is not known
([AR-030](#what-is-not-yet-confirmed)). The tool sends it if you confirm, and promises nothing: it may do nothing at all,
and then switching the node's power off and on is the way.

Nothing restarts by itself: there is no schedule, no repeat, and no restart because of what a read found.

## Try it without a router

`sim` runs the real server against a fake router on `127.0.0.1` that serves the sanitised fixtures, so you can see
every payload with no hardware. It speaks plain HTTP on loopback and never contacts anything else:

```sh
mcp-server-asusrouter sim                         # the healthy mesh, over stdio
mcp-server-asusrouter sim --profile stale_node    # the node the router reports offline while it is alive
mcp-server-asusrouter sim --profile hook_fallback # firmware whose client page is empty (synthetic; same answers as healthy)
mcp-server-asusrouter sim --http                  # the same over HTTP
```

Point an MCP client at it exactly as you would at the real server. To drive it from a script, `scripts/smoke_stdio.py`
shows the exchange (initialize, list the tools, call one) in standard-library Python.

## Safety model

- **Read-only unless you say otherwise.** By default the client has no write method and cannot address a write
  endpoint: the one file that can (`writes.py`) is not even loaded. A test scans the source to check that no other file
  names a write endpoint, and that none names `netool.cgi`, `set_ledg.cgi`, or a diagnostic path.
- **A write is one named action with a fixed template.** With writes on, a second allowlist holds the enabled tools'
  templates: a constant service, constant fields, and parameters that each match a pattern. There is no generic NVRAM
  set, no service taken from a caller, and no passthrough. Every write is previewed, confirmed with a single-use token
  bound to what the preview saw, sent at most once, and read back ([Write tools](#write-tools)).
- **An allowlist is the only door.** Every read is built through one check: an endpoint on the read list, `appGet.cgi`
  hook functions on the read list, `nvram_get` keys on the read list, and hook arguments that are bare identifiers.
  Anything else raises before a socket is opened. Widening it takes a test and a spec reference in the same commit.
  The hooks are `nvram_get`, `cpu_usage`, `memory_usage`, `netdev`, `get_wan_unit`, and `get_clientlist`; the last takes
  no argument, and is asked only when the router's client page carries no data.
- **The `asusrouter` library only parses.** Its connection object writes to the router on its own (it restores LED
  state, probes ping and traceroute endpoints, and falls back to HTTP), so it is never constructed. Only its response
  readers are used, in one file, and a test enforces that.
- **Pinned TLS, no fallback.** HTTPS with the certificate's SHA-256 checked in the handshake. There is no HTTP fallback
  and no upgrade dance; plain HTTP happens only with `ASUSROUTER_ALLOW_INSECURE_HTTP=true`, and the status warns while
  it is on.
- **Secrets are never requested.** Any key matching `psk`, `passwd`, `password`, `_key`, `radius_key`, `secret`,
  `token`, `cookie`, `wpa_`, `serial_no`, or `http_username` is kept off the allowlist and dropped from any parsed
  response before it reaches the cache. A Wi-Fi password, a RADIUS key, or the admin login never appears in a
  response, a log line, a fixture, or an error. This is not configurable.
- **Redaction in tiers.** (1) Secrets: never, as above. (2) WAN identity (IP, gateway, DNS): hidden unless
  `ASUSROUTER_SHOW_WAN_ADDRESSES=true`. (3) Client and node data (MACs, LAN addresses, names, node aliases, SSIDs):
  shown, because that is the purpose. Logs name endpoints, durations, counts, and error codes, never bodies, and mask
  addresses and MACs unless you ask otherwise.
- **Polite to the router.** One session, created on the first call and logged out on shutdown. An expired session
  (the router answers with a JSON error or a login page) gets one re-login and one retry, shared by concurrent calls.
  After a failure it backs off from 30 seconds, doubling to 15 minutes, serving the last good answer meanwhile. It
  stops for good on refused credentials, a captcha, or a required password reset, until restart with new settings;
  it waits out a lockout; and it logs in at most 6 times an hour whatever happens.
- **Cached, so the router is not hammered.** Clients, status, and WAN for 30 seconds; topology for 60 seconds; Wi-Fi
  for 5 minutes; firmware for an hour. Concurrent calls share one fetch.
- **Callers are tiered.** Every read tool is `read`, and no write tool is. Over HTTP, an automated caller is admitted only as a listed Access service
  token, and only for the tiers it is allowed ([What each caller may do](#what-each-caller-may-do)).

## Known limits

What the server cannot tell you, or tells you with a caveat. Nothing here is guessed: where the router does not say,
the field is `null` or `unknown`.

- **Backhaul comes from `re_path`, and only 16 has been seen.** A node with `re_path` 16 and no wireless parent is
  reported `ethernet` ([AR-001](#what-is-not-yet-confirmed)). The other values, the backhaul signal, the cable's link
  rate, and the parent come from the upstream library's source, not from a router ([AR-015](#what-is-not-yet-confirmed)).
  Any value not in that table is `unknown` with the raw `re_path`, and so is one the node's parent fields contradict.
- **Wired clients behind an unmanaged switch are credited to the router.** The router sees them on its own segment,
  which is the truth at layer 2, but it is not the room they are in. Where a client is attached is worked out from the
  router's lists and the client's own record, and where those disagree the record wins ([AR-011](#what-is-not-yet-confirmed)).
- **The stale-node check is a heuristic.** It rests on one observation of one stuck node ([AR-002](#what-is-not-yet-confirmed)).
  A node that is stale in a way that shows neither a port link nor attached clients reads as `offline`.
- **Wi-Fi: base network versus the network you see.** On an AiMesh router the radio's `ssid` is the hidden backhaul
  network; `fronthaul_ssid` is the one devices join, and a guest slot whose SSID is that network is the main network and
  is left out of `guest_networks` ([AR-013](#what-is-not-yet-confirmed)). `clients` per radio counts attachments to the router
  node itself, so it is `null` where two radios share a band, and it excludes clients on other nodes.
- **`width` is the router's own code**, not megahertz, and `channel` is `null` for auto ([AR-014](#what-is-not-yet-confirmed)).
- **`cpu_percent` is an average since boot.** The router reports running totals, not the current load, and one reading
  cannot give a rate. `ram_percent` is current.
- **WAN uptime is not reported.** `uptime_seconds` in `asusrouter_get_wan` is the router's time since boot, not how long
  the WAN has been connected. What a down, connecting, or failed-over WAN looks like was never captured, so `link_up`
  and `internet_up` follow the library's reading of the values ([AR-009](#what-is-not-yet-confirmed)), and so do the
  names of `state` and `stop_reason`: only state 2, stop reason 0, and auxiliary state 0 were ever seen
  ([AR-017](#what-is-not-yet-confirmed)).
- **Client link rates are the node's, in megabits per second, and the payload does not say so.** `rx_rate` and `tx_rate`
  pass the router's `curRx` and `curTx` through: `tx_rate` is the node's transmit rate to the client and `rx_rate`
  its receive rate from the client, as seen on hardware for one client ([AR-012](#what-is-not-yet-confirmed)).
- **Firmware availability for a node comes from its own record.** The router's update check speaks only for the router
  ([AR-007](#what-is-not-yet-confirmed), [AR-010](#what-is-not-yet-confirmed)). An offline node's is `null`.
- **A client is online when its own record says so.** That is the list the web UI's Network Map showed on hardware, and
  `asusrouter_get_status`, `asusrouter_get_topology`, and `asusrouter_list_clients` all count it. AiMesh nodes are not
  clients. A device the router lists under a node but has no record of is not counted; `asusrouter_list_clients` shows
  it, with `online: null`, only when asked for all clients. A client whose band the router does not report is in the
  total but in no band, so the parts can add up to less than the total (on the `healthy` profile, 51 of 52). Reads made
  some seconds apart can still differ, as clients come and go. The counts agreeing with Network Map has not been
  checked again on hardware since the three tools were made to share this rule ([AR-011](#what-is-not-yet-confirmed)).
- **Two other places count something else.** `clients` per radio in `asusrouter_get_wifi` is what the router lists on that
  radio, records or not, and the web UI's AiMesh page counts what it lists under each node.
- **Newer firmware that moved the client list is handled from the library's source, not from a router.** Where
  `update_clients.asp` answers with a page that has no client data, the same records are read from the `get_clientlist`
  hook, and from then on, until the server restarts, only the hook is asked. Neither that page nor the hook's answer has
  been seen on hardware, and which firmware does this is not known ([AR-016](#what-is-not-yet-confirmed)). If the page or
  the answer looks different, `asusrouter_list_clients` fails with `parse_failed`, as the next item says.
- **Client counts can be `null`.** When the router's client list cannot be parsed, the status and the topology still
  answer, with no counts, and `asusrouter_list_clients` fails with `parse_failed`.
- **Answers can be up to an hour old** (firmware), and are marked `stale` when they are older than the cache allows
  because the router could not be read.
- **One router system per instance.** For a second router, run a second instance with its own label.
- **The admin account is the only account stock firmware offers.** By default the server only reads, but the login it
  holds could do more; treat its env file accordingly.

## What is not yet confirmed

Every router behaviour the server relies on that it could not take from documentation is in a registry
(`src/asusrouter_mcp/assumptions.py`), cited in the code where it is relied on, and checked by a test that fails if the
registry and the code drift apart. Each starts as `simulator-only`: the one capture they came from is one observation
of one pair of devices. A hardware pass turns one into `hardware-verified` or `hardware-contradicted`, and nothing is
marked verified that a run did not see. Confidence is about the claim as it stood before any pass, not the code.

The first pass (2026-12-04, a ZenWiFi BT8 router and one ZenWiFi BD5 node on a cable) verified five. Of
the other nine registered at the time, five were seen in part (AR-007, AR-008, AR-009, AR-011, and AR-014) and stay
`simulator-only` until the rest is checked, and four need something that has not happened yet: a second device to log in from (AR-005), a firmware
update (AR-006 and AR-010), or a stuck node (AR-002). Nothing was contradicted. One thing the pass found that is not
an assumption: the three tools counted online clients differently, which is fixed since (see [Known limits](#known-limits)).
AR-015 and AR-017 were added after that pass. The server's own answers for a cabled node and a connected WAN looked right
on 2026-12-22, but nobody compared them with the web UI, so both stay `simulator-only`. AR-016 came later still, from the
library's source and a synthetic fixture alone.

| Id | What the server assumes | Confidence | Status |
|---|---|---|---|
| AR-001 | `re_path` 16 with no wireless parent fields means ethernet backhaul. | medium | `hardware-verified` |
| AR-002 | A node reported offline with a port link up, or clients attached under it, is alive with its management services down (stale), not powered off. | medium | `simulator-only` |
| AR-003 | `wl{n}_nband` gives a radio's true band: 2 is 2.4 GHz, 1 is 5 GHz, 4 is 6 GHz. | medium | `hardware-verified` |
| AR-004 | `isGN` identifies guest clients; the connection-key suffix does not. | medium | `hardware-verified` |
| AR-005 | An API session coexists with web UI and ASUS app sessions, in both directions. | medium | `simulator-only` |
| AR-006 | The router regenerates its HTTPS certificate on a firmware update, so the pin needs refreshing. | low | `simulator-only` |
| AR-007 | A node's `newfwver` and `detect_firmware.asp` agree on whether an update is available. | low | `simulator-only` |
| AR-008 | The AiMesh node list puts the router first (used only when no MAC names the router). | low | `simulator-only` |
| AR-009 | `link_wan` 1 is the WAN port link up, `link_internet` 2 is the internet reachable, and `get_wan_unit` names the unit in use. | medium | `simulator-only` |
| AR-010 | In `detect_firmware.asp`, `webs_state_flag` 0 means no update and non-zero means one is on offer. | low | `simulator-only` |
| AR-011 | How a client's node and wired or wireless attachment is resolved, including wired clients behind a switch being the router's. | low | `simulator-only` |
| AR-012 | `curRx` and `curTx` are the wireless link's current rates in megabits per second, seen from the node (`curTx` is node to client). | low | `hardware-verified` |
| AR-013 | `wl{n}` is the hidden backhaul network and `wl{n}.1` the network clients see, on an AiMesh router. | medium | `hardware-verified` |
| AR-014 | The raw radio settings read as follows: the width code, channel 0 as auto, guest expiry in seconds, and LAN access, plus clients per band from the router node. | low | `simulator-only` |
| AR-015 | Beyond `re_path` 16: the other `re_path` values name the backhaul, `rssi{band}` is the node's uplink signal in dBm, the `wired_port` letter code is the cable's link rate, and the parent is found by matching `pap{band}` to `ap{band}` or by `wired_mac`. | low | `simulator-only` |
| AR-016 | Where `update_clients.asp` carries no client data, the page contains `httpApi.hookGet` and no `originData`, and the `get_clientlist` hook answers with the same records and fields. | low | `simulator-only` |
| AR-017 | The WAN unit's `state_t`, `sbstate_t` (stop reason), and `auxstate_t` values name why it is down as the library reads them, and `link_internet` 2 alone does not make the internet up. | low | `simulator-only` |
| AR-018 | A change is one request whose body is compact JSON with every value as text, and the router's answer names the service it accepted. | medium | `simulator-only` |
| AR-019 | A setting that was taken reads back with its new value within 10 seconds, and one that was not with its old value. | low | `simulator-only` |
| AR-020 | One client is blocked by its entry (type 2) in the router's parental control lists while the master switch is on, and the lists can be saved together with `restart_firewall`. | low | `simulator-only` |
| AR-022 | On firmware that keeps its networks as profiles (`mtlancfg` in `rc_support`, entries in `sdn_rl`), a guest network is a `Guest` or `LEGACY` profile, and changing its flag there and on its AP group, then restarting the radios and that profile, switches it and nothing else. | low | `simulator-only` |
| AR-024 | `led_val` is the router's LED switch (0 off, 1 on), `start_ctrl_led` puts it into effect, and the router's AiMesh entry reports and follows it. Whether the nodes' LEDs follow is not assumed. | low | `simulator-only` |
| AR-026 | The port forwards are one `vts_rulelist` text of `<name>external>ip>internal>protocol>source` rows, a range written `low:high`, saved whole and applied by restarting the firewall, and `lan_ipaddr` with `lan_netmask` is the LAN subnet. | low | `simulator-only` |
| AR-028 | The service `reboot` restarts the router and no AiMesh node, and the router's uptime starts again from zero. | medium | `simulator-only` |
| AR-029 | The mode `device_reboot` with one MAC in `device_list` restarts that node and nothing else, and capability 2, bit 0, says that a node can be restarted so. | medium | `simulator-only` |
| AR-030 | Open: whether a node restart reaches a node that is stale or offline. If it does not, the request restarts nothing else instead. | low | `simulator-only` |

The [hardware checklist](HARDWARE_VALIDATION.md) has a step for each id a read relies on, read-only, saying what to
compare with the web UI and what confirms or contradicts it, and under each step what the pass saw. What only a write
relies on has its step in the [write checklist](HARDWARE_VALIDATION_WRITES.md), which does change the router and is for
its owner. If you run any of the first against your own router, a report is the most useful contribution you can make ([CONTRIBUTING.md](CONTRIBUTING.md)).

## What it will never do

At any version, in any configuration: **flash firmware, factory reset the router, rebuild AiMesh or remove a node, or
change the admin credentials.** They have no code path, with or without the write tools, and a test checks that their
names appear nowhere in the source.

Also not in this server, by design and not just for now: SSH or telnet access, raw NVRAM reads, writes, or passthrough,
command passthrough, MQTT or any other push channel, a plain JSON HTTP API beside MCP, multiple independent routers in
one instance, and automatic remediation (for example rebooting a stuck node on a schedule). If you want the last one,
build it outside the server. See [docs/OUT_OF_SCOPE.md](docs/OUT_OF_SCOPE.md) for each and why.

What the server can change, and only when the owner switches it on, is in [Write tools](#write-tools).

## Deploy

The primary deploy is `deploy/alpine/` (see [Install](#install)). Two optional variants:

### Deployed on every merge (optional)

`deploy/app.toml` is the manifest for [ha-deploy](https://github.com/SDNick484/ha-deploy)'s release
mode, which deploys every merge to `main` whose checks passed and puts the previous release back if
the new one does not come up reporting its commit on `/healthz`. It builds each commit as an
unprivileged user with `deploy/release/build.sh` (a venv and `run.sh`, nothing else), installs it as
`/opt/mcp-server-asusrouter/releases/<sha>`, and points `/opt/mcp-server-asusrouter/current` at it. The
OpenRC script uses `current` when it exists and the plain install otherwise, so one host can move
from `install.sh` to release mode without a reinstall: the settings in
`/etc/mcp-server-asusrouter/env` are never touched. On the deploy host, once:

```sh
# as root, after `sh deploy/alpine/install.sh` has been run at some point (user, settings, service)
vim /etc/ha-deploy/projects.conf      # this server's line: mode=release repo=... user=mcp-asusrouter health=...
rc-service ha-deploy reload
su -s /bin/sh deploy -c 'git -C /srv/mcp/mcp-server-asusrouter pull --ff-only'
su -s /bin/sh deploy -c 'ha-deploy adopt mcp-asusrouter --sha "$(git -C /srv/mcp/mcp-server-asusrouter rev-parse HEAD)"'
rc-update add mcp-server-asusrouter default
```

The CI `release` job (`deploy/release/rehearse.sh`) runs that adoption with the real deployer in an
`alpine:3.24` container, then a deploy of a second commit, and a deploy of a commit that cannot start,
which must end with the previous release running again.

### In a container (optional)

The primary deploy is `deploy/alpine/` (an OpenRC service). `deploy/docker/Dockerfile` builds a non-root image
(user 10001) instead. v1 keeps nothing on disk, so there is no volume. Put the `ASUSROUTER_*` settings in a file of
plain `KEY=value` lines (docker does not strip quotes; `deploy/alpine/env.example` lists them):

```sh
docker build -f deploy/docker/Dockerfile -t mcp-server-asusrouter .
docker run --rm --env-file asusrouter.env mcp-server-asusrouter doctor     # prints the router's TLS pin
docker run -d --name asusrouter -p 127.0.0.1:8709:8709 --env-file asusrouter.env \
  -e MCP_HTTP_BIND=0.0.0.0 -e MCP_PUBLIC_HOSTS=mcp.example.com \
  -e CF_ACCESS_TEAM_DOMAIN=<team>.cloudflareaccess.com -e CF_ACCESS_AUD=<aud tag> \
  mcp-server-asusrouter
```

Inside the container the server has to listen on `0.0.0.0`, which it refuses without the Access settings. The
container needs outbound HTTPS to the router (`ASUSROUTER_PORT`, 8443 by default) and nothing else. CI builds the
image and checks that it runs as non-root and that `serve --http` answers `/healthz`
(`deploy/docker/smoke-test.sh`).
