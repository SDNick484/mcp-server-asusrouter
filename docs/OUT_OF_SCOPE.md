# Out of scope

What mcp-server-asusrouter does not do, and why. The first list is permanent. The second is things the design leaves
out on purpose, where a different tool or a different instance is the answer. The design is in
`docs/specs/2026-12-02-asusrouter-mcp-design.md`; the rules the code keeps are in `CLAUDE.md`.

If you want something here, the usual right move is to build it outside this server, on top of its tools.

## Never, at any version

These have no code path: not behind a flag, not among the write tools, not as a planned issue. A test
(`tests/test_guardrails.py`) fails if their action names or services appear anywhere in `src/`.

| Action | Why it is never here |
|---|---|
| Firmware flash | A bad flash bricks a router, and a router is the one device you cannot fix over the network it carries. Update from the router's own web UI, where you can see the file and the checksum. |
| Factory reset | It erases the configuration and, on an AiMesh system, the pairing with every node. There is no safe preview and no read-back. |
| AiMesh rebuild or node removal | It tears down the mesh and every client's attachment. Re-adding a node is a physical, in-person step. |
| Admin credential change | The server holds the admin login to read, and to make the few changes the owner switched on. A server that can change it can lock its owner out, and anyone who reaches the server could take the router. The router's own credential keys are also kept off both allowlists. |

## Not in this server

| Not done | Why, and what to use instead |
|---|---|
| **SSH or telnet transport** | The web interface answers every question the six tools ask, over one pinned HTTPS connection with one login. A shell on the router is a far larger door than this server needs. |
| **NVRAM passthrough** (reading or writing arbitrary keys) | Reads go through a fixed allowlist of keys, and nothing that looks like a secret is ever requested. A write tool sends one fixed template, never a key a caller names. A passthrough would defeat all of it. Missing a field you need? Widen the allowlist deliberately, with a test, in a pull request. |
| **Command passthrough** | The server runs no command on the router, and offers none to a caller. Diagnostics (`netool.cgi` ping and traceroute, `get_diag_*`) are not requested either. |
| **MQTT or any push channel** | The server answers when asked and caches for a short time. A poller can ask on a schedule. Nothing here keeps a connection open to tell you something changed. |
| **A plain JSON HTTP API beside MCP** | MCP over HTTP, behind Cloudflare Access, is the one network interface. Inventory and monitoring tools connect to it as MCP clients with an Access service token on the `read` tier, and get the same typed payloads. |
| **Automatic remediation** | Rebooting a stuck AiMesh node, or any other repair, on a schedule or on a warning. The server reports a stale node and stops there. If you want a fix to run on its own, build it where you can see it and turn it off, for example in a home automation system that reacts to the `stale_node` warning. Reboots are only ever manual and previewed. |
| **Several routers in one instance** | One instance, one router system, one label. Run a second instance for a second router. |
| **VPN, DDNS, parental controls, speed tests, LED state, Aura lighting, traffic counters** | Outside the six questions the server answers. Some may come later, as reads, if they earn a place. |
| **A read-only router account** | Stock firmware does not offer one, so the server cannot ask for less than the admin login. It uses that login only to read, unless the owner switches on the write tools. |
| **Other firmware** (Asuswrt-Merlin, OpenWrt, vendor forks) | Untried. The endpoints and the response formats may differ. |

## Writes: off by default, and only these

The owner released writes on 2026-12-29, after the version 1 hardware pass. The framework they pass through exists (the
spec's section 11, `src/asusrouter_mcp/writes.py`); each change below becomes possible only when its own tool is built,
and the README's [Write tools](../README.md#write-tools) table lists the ones that are. Anything that is not on this
list is out of scope.

Each is one named action with a fixed parameter template: there is no generic NVRAM set and no free-form service
restart. All are opt-in behind `ASUSROUTER_ENABLE_WRITES` (and a second flag, `ASUSROUTER_ENABLE_DISRUPTIVE`, for
reboots), previewed first, confirmed with a single-use token that expires in two minutes and is bound to the tool, its
arguments, and a hash of the state it saw, and read back after.

| Planned write | Tier |
|---|---|
| Block or unblock a client's internet access | everyday |
| Guest network on or off | everyday |
| LEDs on or off | everyday |
| Port forward add or remove | costly |
| Reboot the router, or one AiMesh node | power-off, needs the second flag |

An open question for the write hardware pass: whether the router's node reboot reaches a node in the stale state, since
its sync port was closed when stuck.
