# Hardware validation checklist

Every router behaviour this server relies on that it could not take from documentation is in the registry
(`src/asusrouter_mcp/assumptions.py`, ids `AR-nnn`). Each starts as `simulator-only`: it came from one
read-only capture of one ZenWiFi BT8 router with one ZenWiFi BD5 node, replayed through a simulator. This checklist is
how each one is confirmed or overturned against a real router.

**Where it stands.** The first pass ran on 2026-12-04 on that same pair of devices. Steps 1 to 4, 6 to 9, 13 to 16, 18,
and 20 have run. Step 10 was started and not finished. Steps 11, 12, 17, and 19 have not run, steps 5 and 21 to 23 are
deferred, and step 24 was added after the pass. [Results](#results) has the outcome for each id, and each step that ran has a dated Result under it.

It is run by a person at the router together with an assistant, one step at a time. Each step stands alone: it says
which ids it verifies, what to do, what to compare it with in the router's web UI, what result confirms the claim, what
result contradicts it, and how to record the outcome. Nothing in this checklist changes the router's configuration.
What the write tools rely on is checked separately, in [HARDWARE_VALIDATION_WRITES.md](HARDWARE_VALIDATION_WRITES.md),
whose every step does.

If you are not the owner and you run any of it against your own router, a report is the most useful contribution you can
make: open a hardware report ([CONTRIBUTING.md](CONTRIBUTING.md)) with the step numbers, what you saw, and no real
addresses.

## Before you start

1. The server is installed and configured against the real router (`ASUSROUTER_HOST`, `ASUSROUTER_USERNAME`,
   `ASUSROUTER_PASSWORD`, and `ASUSROUTER_TLS_SHA256` pinned after checking the certificate in the web UI), and
   `mcp-server-asusrouter doctor --login` passes. Step 1 repeats that check and takes the baseline.
2. The assistant can call the six tools (`asusrouter_get_status`, `asusrouter_list_clients`,
   `asusrouter_get_topology`, `asusrouter_get_wan`, `asusrouter_get_wifi`, `asusrouter_get_firmware`), and the person
   has the router's web UI open in a browser.
3. **The write tools stay off while this checklist runs.** Nothing here prepares or enables a write, and
   `ASUSROUTER_ENABLE_WRITES` and `ASUSROUTER_ENABLE_DISRUPTIVE` stay unset. They have their own pass, after this one.

### Ground rules

- **Read-only.** A step may ask the person to look at the web UI, move a device, or switch a client off. No step asks
  anyone to save a setting in the web UI. The one exception that makes the router do something is the optional manual
  check in step 21, which changes no setting and which you may skip.
- **Kinds of step.** Each step has a Kind:
  - `run now`: nothing but tool calls and looking at the web UI.
  - `needs a physical action`: a cable, a device, or a client has to be moved or switched off and on. Skip it if it is
    not convenient and say so.
  - `needs a physical action, service interruption`: the network or the internet is down while it runs. Skip it unless
    nobody needs the network for a few minutes, and say so.
  - `deferred`: it can only happen later (a firmware update, a stale node, a different setup). Skip it in this pass,
    say so, and leave the id `simulator-only`.
- **Caches.** The server caches each answer, so a call straight after a change can show the old state. Wait out the
  time before re-reading, or restart the server to start with an empty cache:

  | Tool | Cached for |
  |---|---|
  | `asusrouter_get_status`, `asusrouter_list_clients`, `asusrouter_get_wan` | 30 seconds |
  | `asusrouter_get_topology` | 60 seconds |
  | `asusrouter_get_wifi` | 5 minutes |
  | `asusrouter_get_firmware` | 1 hour |

  A payload with `stale: true` is the last good answer, not a fresh read: it does not count as a result.
- **Menu names.** The web UI paths below are the ones on the ZenWiFi BT8 with stock firmware 3.0.0.6. Other models name
  things a little differently: use whichever page shows the same fact.
- **Placeholders only.** The checklist and every note you record use placeholders (`AA:BB:CC:00:00:01`, `node-1`,
  `router.example.com`) for anything real. The step says where to read the real value; it never says what it is. Do not
  write a real MAC, address, hostname, SSID, or serial into the registry, the README, a PR, or a report.
- **Stop on a surprise.** If a tool errors with `credentials_refused`, `locked_out`, `captcha_required`, or
  `reset_required`, stop the pass: do not retry in a loop, and look at the router's web UI before continuing.

### Recording a result

Each step ends with a Record line. For a step tied to an id, the result goes in the registry entry in
`src/asusrouter_mcp/assumptions.py`:

- Confirmed: set `status="hardware-verified"` and `note="<model>, firmware <version>, <date>: what was seen"`.
- Contradicted: set `status="hardware-contradicted"` and put what was seen instead in `note`. The code must then stop
  relying on the claim, which is a separate change in the same PR or a follow-up (the README's table row for the id
  changes with it).
- Skipped, deferred, or inconclusive: change nothing. The id stays `simulator-only`. Say in the pass report which step
  was skipped and why.
- An id with several steps changes only when every step that lists it has a result and they agree, or when any one of
  them contradicts it. If a step can only check part of a claim (for example one half of AR-014), the claim stays
  `simulator-only` until the rest is checked, or a later change narrows the claim to the part that was.

A `note` needs the model, the firmware, and the date, and nothing identifying. The registry's tests fail on a status
without a note. Steps with no id (marked "not tied to an AR id") have no registry entry: write the result in the pass
report, and if it contradicts what the code does, file an issue; if code depends on it, add an id first.

## Which step confirms what

| Id | Steps |
|---|---|
| AR-001 | 3 |
| AR-002 | 23 |
| AR-003 | 7 |
| AR-004 | 14 |
| AR-005 | 17 |
| AR-006 | 22 |
| AR-007 | 20, 23 |
| AR-008 | 4 |
| AR-009 | 18, 19 |
| AR-010 | 21 |
| AR-011 | 9, 10, 11, 12, 13 |
| AR-012 | 15 |
| AR-013 | 7 |
| AR-014 | 8 |
| AR-015 | 3, 5 |
| AR-016 | 24 |
| AR-017 | 18, 19 |

Not tied to an AR id: steps 1, 2, 6, and 16. Deferred: 21, 22, and 23 (and 5 when there is no wireless backhaul
node, and the stub half of 24 unless the firmware serves one). Needing a physical action: 10, 11, 12, and 19 (19 is a service interruption).

## Results

The pass of 2026-12-04: a ZenWiFi BT8 router (firmware 3.0.0.6.102_58601) with one ZenWiFi BD5 node on a cable
(firmware 3.0.0.6.102_58395). The six tools were called through the deployed server, and each answer was compared with
the router's web UI, read in the owner's logged-in browser session. Nothing was saved or pressed in the web UI.

| Id | Steps | Status | What the pass saw |
|---|---|---|---|
| AR-001 | 3 | `hardware-verified` | The node on a cable read `ethernet` with `re_path` 16. |
| AR-002 | 23 | `simulator-only` | Not run: no node was stuck. |
| AR-003 | 7 | `hardware-verified` | All three bands matched the web UI. |
| AR-004 | 14 | `hardware-verified` | The same 10 clients were guests in the web UI and in the payload. |
| AR-005 | 17 | `simulator-only` | Not run: it needs a second device. |
| AR-006 | 22 | `simulator-only` | Not run: it needs a firmware update. The baseline was taken in step 1. |
| AR-007 | 20, 23 | `simulator-only` | Step 20 confirmed the online-node case. Step 23 has not happened. |
| AR-008 | 4 | `simulator-only` | The router was named by its LAN MAC, so the fallback this covers never ran. |
| AR-009 | 18, 19 | `simulator-only` | Step 18 confirmed the up values. Step 19 was skipped. |
| AR-010 | 21 | `simulator-only` | Not run: no update was on offer. |
| AR-011 | 9, 10, 11, 12, 13 | `simulator-only` | Steps 9 and 13 confirmed placement and bands. Steps 10 to 12 are open. |
| AR-012 | 15 | `hardware-verified` | The rates are megabits per second, seen from the node. The claim was corrected to say so. |
| AR-013 | 7 | `hardware-verified` | The hidden and visible networks matched. Interface names were not checked. |
| AR-014 | 8 | `simulator-only` | Channel, width, and clients per band matched. Guest expiry and LAN access could not be checked. |
| AR-015 | 3, 5 | `simulator-only` | Added after the pass. A reading on 2026-12-22 is under step 3. Step 5 needs a wireless backhaul. |
| AR-016 | 24 | `simulator-only` | Added after the pass. Step 24 has not run. |
| AR-017 | 18, 19 | `simulator-only` | Added after the pass. A reading on 2026-12-22 is under step 18. Step 19 has not run. |

Found outside the registry: the client counts of the three tools disagree with each other and, for two of them, with
the web UI's Network Map (step 9; fixed since by issue #36, and not read again on hardware). No step contradicted an assumption.

## Steps

### Step 1: Doctor, pin, and login

**Verifies:** none (not tied to an AR id). Baseline for step 22.

**Kind:** run now

**Do:** On the machine that runs the server, run `mcp-server-asusrouter doctor --login`. Run it with the server's settings in the environment: for the Alpine service, that is the `doctor` command in the README's Install section with `--login` added, which loads the service's env file first. In a browser, open the router's
web UI and view the certificate it presents (click the padlock, then the certificate details), and read its SHA-256
fingerprint. Write down the model and the firmware version shown in the web UI (Administration, Firmware Upgrade) and
the first eight hex digits of the fingerprint, for step 22. Do not copy the fingerprint into the repository.

**Confirms:** `doctor` prints `Config: OK`, `TLS: matches ASUSROUTER_TLS_SHA256`, and `Login: OK (logged out again)`,
exits 0, and the fingerprint matches the one the browser shows.

**Contradicts:** Any other line, a non-zero exit, or a fingerprint that differs from the browser's. Stop: the pin is
wrong, the credentials are wrong, or something else is answering at the address. Fix that before any other step.

**Record:** Nothing in the registry. Put the model, the firmware, and the date in the pass report.

**Result (2026-12-04):** confirmed. ZenWiFi BT8, firmware 3.0.0.6.102_58601. The owner ran `doctor --login` on the
server's host: the three OK lines, exit 0. The owner compared the fingerprint with the certificate the browser showed,
and it matched. The owner holds the step 22 baseline; it is not in the repository.

### Step 2: Status on a healthy mesh

**Verifies:** none (not tied to an AR id). It covers the library's hook arguments `cpu_usage(appobj)`,
`memory_usage(appobj)`, and `netdev(appobj)` answering as the fixtures show, and the `uptimeStr` form.

**Kind:** run now

**Do:** Call `asusrouter_get_status`. Compare with the web UI: `model` and `firmware` against the Firmware Upgrade page;
`uptime_seconds` against the uptime shown on the System Log page (General Log tab); `nodes` against the AiMesh page
(every node online is `online`); `clients.online` against the count of online devices on Network Map, Clients;
`cpu_percent` and `ram_percent` against the router's System Information or performance page, where the model has one
(`cpu_percent` is the share since boot, so it is a rough check, not an equality).

**Confirms:** `status` is `ok`, `problems` is empty, and `cpu_percent`, `ram_percent`, and `uptime_seconds` are numbers
that are plausible against the web UI (within a few percent for RAM, within a minute for uptime). The node counts match
the AiMesh page. No `parse_failed` error.

**Contradicts:** An error naming an endpoint (`parse_failed`), a null `cpu_percent`, `ram_percent`, or
`uptime_seconds` while the web UI shows a value, an uptime that is off by more than a few minutes or a different form on
this firmware, or node counts that disagree with the AiMesh page.

**Record:** Nothing in the registry. Write the result in the pass report. If a hook argument is refused or the uptime
form differs, file an issue: the parser needs a change.

**Result (2026-12-04):** confirmed, except the client count. `uptime_seconds` matched the System Log page to the second
(the two reads were 7 seconds apart and 7 seconds different, at 35 days of uptime). `ram_percent` was 57 on both. The
model, the firmware, and one node online matched. `cpu_percent` was a number (31.4) and was not compared, since it is
the share since boot. `clients.online` did not match Network Map: see step 9.

### Step 3: Topology on a healthy mesh, ethernet backhaul

**Verifies:** AR-001, and the wired link rate half of AR-015.

**Kind:** run now

**Do:** With every node healthy and connected to the router by ethernet cable, call `asusrouter_get_topology`. On the
AiMesh page of the web UI, read each node's backhaul (a node on a cable shows an ethernet connection; a wireless one
shows a band), and the link speed the web UI shows for that cable, wherever it shows one.
Look at the node's own `backhaul`, `re_path`, `backhaul_link_rate_mbps`, and `backhaul_parent` in the payload.

**Confirms:** For each node the AiMesh page shows as wired, the payload has `backhaul: "ethernet"` with `re_path` `16`
and `state: "online"` with empty `state_evidence`, and `backhaul_link_rate_mbps` equals the web UI's link speed (for
example 1000 for a gigabit link). `backhaul_parent` is the MAC of the router, or of the node the cable runs to.

**Contradicts:** A wired node whose `re_path` is not 16 (the payload shows the raw value, so write it down), or a node
the AiMesh page shows on a wireless backhaul that the payload calls `ethernet`. Or a `backhaul_link_rate_mbps` that
differs from the web UI's link speed, or null where the web UI shows one.

**Record:** AR-001: `hardware-verified` with a note such as "BT8 router, BD5 node on cable, firmware X, date: re_path 16
and ethernet matched the AiMesh page". If contradicted, set `hardware-contradicted` and write the `re_path` seen and the
actual backhaul. AR-015: write the link rate result in the pass report; the id changes only when step 5 has its result
too (see the rules above), or if this half is contradicted, in which case set `hardware-contradicted` and write the
letter code the router sent (the payload shows only the Mbps) and the speed the web UI showed.

**Result (2026-12-04):** confirmed. The AiMesh page showed the node's uplink as ethernet at 1 Gbps, and the payload had
`backhaul: "ethernet"`, `re_path` 16, `state: "online"`, and empty `state_evidence`. AR-001 is `hardware-verified`.

**Reading (2026-12-22):** the same pair on the same firmware, through the deployed server, after the backhaul fields were
added. The node had `backhaul: "ethernet"`, `re_path` 16, `backhaul_link_rate_mbps` 1000, a null `backhaul_rssi_dbm`,
and the router's MAC as `backhaul_parent`. This is the server's own answer: the web UI was not read that day. The rate
is the 1 Gbps the AiMesh page showed on 2026-12-04. AR-015 stays `simulator-only`.

### Step 4: The router's own row and the node order

**Verifies:** AR-008. It also covers whether the router's `lan_hwaddr` is its mesh MAC in the node list on this model.

**Kind:** run now

**Do:** Call `asusrouter_get_topology`. Find the router's MAC in the web UI (the router's page under Network Map, or
Administration, System Information; on a router the LAN MAC is also on its label). Compare it with the `mac` of the row
whose `role` is `router`, and check that this row is the first in `nodes`.

**Confirms:** The `router` row is first, and its `mac` is the router's own MAC as the web UI shows it. Each node's `mac`
and `label` match the AiMesh page.

**Contradicts:** The router is not first, the `router` row carries a node's MAC (or a node carries the router's), or the
router's MAC in the payload matches neither the web UI's LAN MAC nor its label MAC.

**Record:** AR-008: `hardware-verified` or `hardware-contradicted`. In the note say whether the match was by LAN MAC or
by label MAC, since AR-008 is only the fallback when neither matches.

**Result (2026-12-04):** the `router` row was first and its `mac` was the LAN MAC the web UI shows; the node's `mac` and
`label` matched the AiMesh page. AR-008 stays `simulator-only` all the same, by the owner's decision: the match was by
LAN MAC, so the fallback AR-008 covers never ran, and the tool sorts the router first whatever order the router sends,
so the raw order cannot be seen from the payload. Confirming AR-008 needs the raw onboarding answer.

### Step 5: Other `re_path` values and a wireless backhaul node

**Verifies:** AR-015 (the `re_path` values, the backhaul signal, and the parent). Extends step 3, which checks the
wired link rate half.

**Kind:** deferred. Only possible when a node is on a wireless backhaul, or a different model is added. Skip it when
every node is wired, and say so.

**Do:** Call `asusrouter_get_topology` with a node on wireless backhaul. Read the AiMesh page for that node's parent,
the band it uses, and the signal it shows for the link. Compare them with the node's `backhaul`, `re_path`,
`backhaul_rssi_dbm`, and `backhaul_parent`. If another node is wired behind a node (not the router), or a node uses a
different `re_path` than before, repeat for it and write the raw `re_path` down each time.

**Confirms:** `backhaul` is the band the AiMesh page shows, and `re_path` is a value other than 16 that you write down
and that matches the table in AR-015 (2 for 2.4 GHz, 4, 6, 8, or 10 for 5 GHz, 128 for 6 GHz, 512 for an MLO backhaul).
`backhaul_rssi_dbm` is the signal the AiMesh page shows, in dBm, within a few dB (the page may round or round
differently), and `backhaul_parent` is the MAC of the node the AiMesh page names as the parent.

**Contradicts:** `backhaul` is `unknown` or `ethernet`, or names the wrong band, for a node whose parent the AiMesh page
shows. Or the signal is null, or is another band's, or is not dBm (a percentage, a bar count); or the parent is null or
names the wrong node. Or a `re_path` that the table says is one backhaul while the AiMesh page shows another.

**Record:** AR-015, with step 3: `hardware-verified` with the model, firmware, date, and each `re_path` seen with its
band, once every part was checked. A `re_path` in the table that no node used was not checked: say so in the note, and
narrow the claim in a follow-up before verifying it. If contradicted, set `hardware-contradicted` and write what the router sent (the raw `re_path`, which `rssi`
field held the signal, and the unit) and the code stops relying on that part in a follow-up.

**Result (2026-12-04):** not run. Deferred: the one node is on a cable.

### Step 6: The wireless data arrives in one request

**Verifies:** none (not tied to an AR id). Covers the single large `hook_wlan` request (one `appGet.cgi` call with every
radio nvram key, 193 `nvram_get` entries, about 4.7 KB before URL quoting) being accepted in one request. The phase 0
captures used the library's smaller requests.

**Kind:** run now

**Do:** Restart the server so the cache is empty, then call `asusrouter_get_wifi`. Watch for an error.

**Confirms:** An answer with a `radios` list of the router's radios, each with an `interface`, `band`, and `ssid` that
are not null, and no error.

**Contradicts:** `parse_failed` naming the radio endpoint, an `unreachable` error only on this tool while the others
work, or radios with every field null. That would mean the router refuses or truncates a request that long.

**Record:** Nothing in the registry. Write the result in the pass report. If the request is refused, file an issue: it
must be split into smaller requests.

**Result (2026-12-04):** confirmed, without the restart. The first `asusrouter_get_wifi` call of the session came back
fresh (`stale: false`) with three radios, each with an `interface`, `band`, and `ssid`, and no error. The cache is
filled only by a successful request, so a fresh answer means the single large request was accepted.

### Step 7: Band labels, the visible network, and the hidden backhaul network

**Verifies:** AR-003, AR-013.

**Kind:** run now

**Do:** Call `asusrouter_get_wifi`. In the web UI, open Wireless, General, and look at each band's name (2.4 GHz, 5 GHz,
6 GHz where present) and the SSID shown for it. Compare each radio row's `band` with that page, and `fronthaul_ssid`
with the SSID the web UI shows for the band. The radio row's own `ssid` should be a different, hidden network: its
`hidden` is `true`. Read each radio's interface name from the System Information page if the
model shows it and compare it with `interface`; if it does not, treat `interface` as unchecked and say so in the note.
Check also that the radios are listed in the order of their units (the first radio is the first interface, and so
on).

**Confirms:** Every radio's `band` is the band the web UI names for that radio (a band label that came from `nband`, not
from the interface name or position), `fronthaul_ssid` is the SSID the web UI shows for that band, and the radio row's
`ssid` has `hidden: true` and is a network the web UI does not show as a normal one (the AiMesh backhaul).

**Contradicts:** A radio's `band` is not the one the web UI names for it, `fronthaul_ssid` is not the SSID the web UI
shows for that band, or `hidden` is `false` for a network the web UI lists as normal.

**Record:** AR-003 and AR-013, each separately: `hardware-verified` with the model, firmware, and "bands matched the
Wireless page". If the interface names could not be read, say so in the AR-013 note. On a contradiction, write the
band or SSID seen.

**Result (2026-12-04):** confirmed. The three radios read 2.4 GHz, 5 GHz, and 6 GHz as the web UI names them. Each
`fronthaul_ssid` was the name the web UI shows for that band, and each radio's own `ssid` had `hidden: true` and was not
listed as a network. AR-003 and AR-013 are `hardware-verified`. The interface names and their unit order were not read
from the web UI, and the AR-013 note says so.

### Step 8: Radio settings against the web UI

**Verifies:** AR-014.

**Kind:** run now. The guest-expiry and LAN-access part needs a guest network that is already set up with a time limit or
LAN access; this step never turns one on. When none exists, that part stays unchecked and AR-014 stays `simulator-only`.

**Do:** Call `asusrouter_get_wifi`. In the web UI under Wireless, General, read each band's channel bandwidth setting
and channel (Auto or a number). Compare with each radio row's `width` (a router code, not megahertz) and `channel`
(`null` means auto). Under Guest Network, if a network has a time limit set or LAN access allowed, compare it with that
guest network's `expires` (seconds, `null` for none) and `lan_access`. Compare each radio's `clients` with the number of
clients the web UI shows for that band on the router node (Network Map, Clients, filtered by the band).

**Confirms:** `channel` is `null` exactly where the web UI says Auto, each `width` code maps consistently to one
bandwidth setting (write the mapping down), `expires` and `lan_access` follow the guest settings (and whether `expires`
is the setting or the time remaining), and `clients` per band matches the router node's attachments.

**Contradicts:** A band set to Auto with a number in `channel`, or the reverse; one `width` code for two different
bandwidth settings; `expires` in a unit other than seconds; `lan_access` opposite to the web UI; or client counts that
do not match.

**Record:** AR-014 when every part was checked: `hardware-verified` with the width mapping in the `note`. A part that
cannot be checked here leaves the id `simulator-only`. The code may translate `width` to megahertz in a later change,
using the mapping.

**Result (2026-12-04):** partly confirmed; AR-014 stays `simulator-only`. `channel` was `null` on the one band the web
UI had on Auto (6 GHz) and the fixed number on the other two. The `width` mapping seen: `2` is 40 MHz (2.4 GHz), and `1`
is the widest automatic setting, 20/40/80/160 MHz on 5 GHz and 20/40/80/160/320 MHz on 6 GHz (the web UI's own option
values are these codes). `clients` per band was 20, 5, and 1, the web UI's band totals less the node's. The one guest
network has no time limit and its LAN access setting was not read, so `expires` and `lan_access` are unchecked.

### Step 9: Clients per node against the web UI's client list

**Verifies:** AR-011. Also covers the router's wired lists, which hold clients seen behind a node, being deduplicated the
way the counts in `asusrouter_get_status` assume.

**Kind:** run now

**Do:** Call `asusrouter_list_clients` with `online` left at its default, and `asusrouter_get_status`. In the web UI,
open Network Map, Clients, and note for each connected client its connection (wired or the band) and, where the page
shows it, the node it is on. Compare the whole list: each client's `connection`, `band`, and `node_label` or `node_mac`
against the UI, and `clients.wired`, the per-band counts, and `clients.online` in the status against the UI's counts
(clients behind an unmanaged switch are the router's). Use `node` to look at one node at a time.

**Confirms:** Every client the web UI shows as connected appears with the same connection type, band, and node, and the
status counts match the UI's counts (AiMesh nodes themselves are not counted as clients). The `client_counts` totals of
`asusrouter_get_topology` add up to the same number.

**Contradicts:** A client on the wrong node, a wired client listed as wireless or the reverse, a wired client behind a
switch credited to a node, a client counted twice in the status counts, or counts that differ from the UI by more than a
client that joined between the two reads.

**Record:** AR-011 only after steps 10 to 13 have results too. Write mismatches (placeholder names only) in the pass
report.

**Result (2026-12-04):** placement confirmed, counts not. Every client in the web UI's Network Map client list (52: 20
wired, and 23, 8, and 1 on the three bands) had the same connection type, band, and node in `asusrouter_list_clients`,
including the 6 on the node, which matched the AiMesh page's list for it. The counts differed:

- `asusrouter_list_clients` returned the web UI's clients plus two rows it does not show: the AiMesh node itself, as a
  wired client of the router, and one MAC with no record (no address, no name, `guest: null`) listed as online and
  wired. Apart from those it is the tool that matches Network Map.
- `asusrouter_get_status` reported 45 to 48 online over several reads (13 to 16 wired), 6 or 7 wired clients short of
  Network Map. It counts only the per-node attachment lists, and several online wired clients are in none of them. Its
  total equals the AiMesh page's (39 on the router and 6 on the node).
- `asusrouter_get_topology` summed to 52 to 54, close to Network Map by coincidence: the router's wired count includes
  the node's 6 wireless clients a second time and leaves out the same wired clients the status does.

No client was on the wrong node or of the wrong type, so this does not contradict AR-011, which waits on steps 10 to 12.
The counts are issue #36 (one definition of an online client across the three tools).

**Since then:** the three tools share one rule, taken from this result: a client is online when its own record says so,
AiMesh nodes are not clients, and a MAC with no record is not counted. The counts need reading again against Network Map.
Look also for a MAC with no record that is listed under a radio (`online: null` with a `band`): the one seen in this
pass was wired, so whether Network Map leaves out a wireless one too is not known.

### Step 10: A wired client behind a switch, and one on a node's port

**Verifies:** AR-011 (an online wired client in no node's list is on the router).

**Kind:** needs a physical action. Plug one wired client into a plain switch on one of the router's LAN ports, and
another into a LAN port on a node.

**Do:** After the router shows both clients as connected, wait out the 30 second cache, then call
`asusrouter_list_clients` with `connection` set to `wired` and find the two clients (the `query` argument takes a name,
IP, or MAC). Confirm in the web UI which node each is on (Network Map, Clients).

**Confirms:** The client behind the switch on the router has `node_mac` equal to the router's MAC. The client on the
node's port has the node's MAC as `node_mac`. Neither needed any wireless parent field to be placed.

**Contradicts:** The client on the node's port is placed on the router, or the client behind the switch on the router is
placed on a node or has a null `node_mac`.

**Record:** AR-011, with step 9 and steps 11 to 13: note which cases were seen.

**Result (2026-12-04):** started, not finished. Three wired clients were plugged in during the pass and all three were
credited to the router, as the web UI showed, but which of them sat behind a switch was not written down, and the cable
to the node's port turned out to be faulty: the node's spare port showed its link down and the web UI listed no wired
device on the node. To be run again.

### Step 11: Moving a wireless client between nodes

**Verifies:** AR-011 (a client listed under two nodes is where its own record puts it).

**Kind:** needs a physical action. Move one wireless client from the router to a node and back, for instance by
carrying a phone to the node.

**Do:** Before the move, call `asusrouter_list_clients` with `query` set to the client and record its `node_mac`. Carry
the client next to the node until the web UI (Network Map, Clients) shows it on the node. Wait out the 30 second cache,
and call again. Move it back, wait, and call a third time. The router can briefly list a client under both nodes: if
you can, call during the move too.

**Confirms:** `node_mac` follows the client: the router before, the node after the move, the router again after moving
back, as the web UI shows each time, even when the router briefly lists the client under both.

**Contradicts:** `node_mac` stays on the old node after the web UI shows the client moved (and after a full minute), or
flips to the wrong node while the client is listed under both.

**Record:** AR-011, with steps 9, 10, 12, and 13.

**Result (2026-12-04):** not run.

### Step 12: A client that goes offline

**Verifies:** AR-011 (a record that says offline beats being listed under a node).

**Kind:** needs a physical action. Switch off one connected client (turn off a phone's Wi-Fi, for example).

**Do:** Call `asusrouter_list_clients` with `online` set to `null` and `query` set to the client, immediately after
switching it off, then again after a minute and the 30 second cache. Compare with the web UI's client list.

**Confirms:** As soon as the web UI shows the client offline, the payload has `online: false` with `node_mac` and `band`
null, whatever the node lists show. Before the router notices (a few seconds to a minute) it may still read online: that
is the router's lag, not a fault.

**Contradicts:** The web UI shows the client offline and the payload (fresh, not `stale`) still shows it online, or it
is offline with a node or band filled in.

**Record:** AR-011, with steps 9 to 11 and 13.

**Result (2026-12-04):** not run.

### Step 13: Wired or wireless, and the band, per client

**Verifies:** AR-011 (`isWL` 0 means wired, any other value means wireless), and that bands read from the connection keys
cover this model.

**Kind:** run now. Needs at least one wired client and one wireless client on each band the router has. A band with no
client stays unchecked.

**Do:** Call `asusrouter_list_clients` with `connection` set to each of `wired`, `2.4GHz`, `5GHz`, and `6GHz` in turn.
For one client of each kind, compare its `connection` and `band` with what the client itself says (its own Wi-Fi
status shows its band) and with the web UI. Then call it once with `connection` set to `wireless` and look for any
wireless client whose `band` is `null`.

**Confirms:** Wired clients show `wired` with a null band, and each wireless client shows the band it is really on. No
wireless client has a null band.

**Contradicts:** A wired client shown as wireless or the reverse, a wrong band, or an online wireless client with a null
band (a connection key this model uses that the server does not know, for example a second 5 GHz radio). Write down the
model and what the client reports.

**Record:** AR-011, with steps 9 to 12. A null band on an online wireless client is also an issue to file.

**Result (2026-12-04):** confirmed. With `connection` set to `wired`, 22 rows, each `wired` with a null `band`. With
`wireless`, 30 rows, none with a null `band`, and each row's band was the one the web UI shows for that client. Of the
band filters only `6GHz` was called on its own, and it returned the one client the web UI shows there. The comparison
was with the web UI; a client's own Wi-Fi status was not read for each band. Recorded with AR-011 when steps 10 to 12 have results.

### Step 14: Guest clients

**Verifies:** AR-004.

**Kind:** run now when a guest network is in use and a client is on it. Otherwise the step cannot be done, and AR-004
stays `simulator-only`. It does not turn a guest network on.

**Do:** Call `asusrouter_list_clients` and find a client the web UI shows on a guest network (Guest Network page, or the
client's page under Network Map, Clients). Also call `asusrouter_get_wifi` and match the guest slot's `index`, `band`,
and `ssid` with the Guest Network page. Compare each client's `guest` flag with the web UI for at least one guest
client and one main-network client, and, if the guest SSID exists on more than one band or slot, for each.

**Confirms:** The guest client has `guest: true`, every main-network client has `guest: false`, and no guest client is
mistaken for a main client (or the reverse) because of a number at the end of the connection key (`2G_1`, `5G_2`).

**Contradicts:** A guest client shown as not a guest, a main-network client shown as a guest, or the flag following the
slot number in a way that gives the wrong answer.

**Record:** AR-004: `hardware-verified` or `hardware-contradicted`, with the slot number and band in the `note`.

**Result (2026-12-04):** confirmed. The web UI's guest network page listed 10 clients, and they were the same 10 the
payload flagged `guest: true`, each on the same band (8 on 2.4 GHz, 2 on 5 GHz; one attached to the node). The guest
network is slot `index` 2 on both bands. Every other client was `guest: false`, except the one MAC with no record, which
is `null`. AR-004 is `hardware-verified`.

### Step 15: Link rates and their unit and direction

**Verifies:** AR-012.

**Kind:** run now, with one wireless client whose own link speed can be read (its Wi-Fi status, or a link speed test
on the client).

**Do:** Call `asusrouter_list_clients` and find that client. Read its link speed from the client (for a laptop, the
Wi-Fi properties show the negotiated rate for receive and transmit). Compare `rx_rate` and `tx_rate` with the client's
receive and transmit rates. Repeat for a second client on another band or at another distance if you can, and look at a
wired client's row.

**Confirms:** `rx_rate` and `tx_rate` track the client's own link rates in a known unit (write down the unit, probably
megabits per second) and in a known direction (whether `rx` is the client's receive or the node's), and a wired client
has both null.

**Contradicts:** Values that do not follow the link speed (cumulative counters, or the same number whatever the speed),
or numbers on a wired client.

**Record:** AR-012: `hardware-verified` with the unit and direction in the `note`, or `hardware-contradicted` saying what
the numbers turned out to be. Until then the payload states no unit. Giving it one is a later code change.

**Result (2026-12-04):** confirmed, with the unit and direction now known, and the claim corrected to state them. The
web UI's client list shows the same two numbers per client as Tx and Rx rates in Mbps, and its Tx equals `tx_rate`. One
5 GHz laptop's own link report gave about 720 Mbit/s receive and 144 Mbit/s transmit while the payload had `tx_rate` 648
and `rx_rate` between 144 and 216: megabits per second, seen from the node (`tx_rate` is node to client). Wired rows had
both null. One client on one band was compared with its own reading. AR-012 is `hardware-verified`. The payload still
states no unit.

### Step 16: Time connected

**Verifies:** none (not tied to an AR id). Covers `wlConnectTime` in formats beyond `HH:MM:SS`, such as a day count.

**Kind:** run now, once some wireless client has been connected for more than a day.

**Do:** Call `asusrouter_list_clients` and find a wireless client that has been connected for more than a day (the web UI
shows its connection time). Compare `connected_seconds` with it.

**Confirms:** `connected_seconds` is within a minute of the web UI's connection time.

**Contradicts:** `connected_seconds` is null for an online wireless client, or off by a large amount.

**Record:** Nothing in the registry. Write the router's format for a long connection in the pass report; if the server
reads it as unknown, file an issue.

**Result (2026-12-04):** confirmed. The web UI shows a long connection as hours, minutes, and seconds with the hours
running past 24 (over 200 hours for one client), not as a day count. `connected_seconds` matched it to within seconds
for two clients, one connected for more than 8 days and one for about a day and a half.

### Step 17: Sessions alongside the web UI and the app

**Verifies:** AR-005. It also covers the sources being read one after another within their cache times staying within
what the router tolerates alongside the web UI and the ASUS app.

**Kind:** run now. Needs a second device (a phone with the ASUS app, or another computer with a browser) on another
address.

**Do:** Call `asusrouter_get_status` to start the server's session. Then, from the second device, log in to the router's
web UI and to the ASUS app, look around, and log out of each. During this, and for 15 minutes afterwards, call all six
tools in turn about every 40 seconds (once past the 30 second caches), and keep using the web UI.

**Confirms:** Every call answers with fresh data (`stale: false`) and no `credentials_refused`, `locked_out`,
`captcha_required`, `backing_off`, or `unreachable` error; the web UI and the app work the whole time and neither shows
a "session expired" or "already logged in" message because of the server, and the server did not need a second login
that fails.

**Contradicts:** The server's session is dropped when the web UI or the app logs in (repeated logins, or a
`credentials_refused` that goes away on restart), the web UI or the app is logged out when the server reads, or the
router shows a captcha or a lockout.

**Record:** AR-005: `hardware-verified` with the note saying how long, how many tool calls, and that the web UI and app
were used from another address; or `hardware-contradicted` with which direction failed. Do not repeat the polling for
long: a lockout needs the router's own wait.

**Result (2026-12-04):** not run.

### Step 18: WAN state on a healthy connection

**Verifies:** AR-009 (the up values), AR-017 (the up values).

**Kind:** run now

**Do:** With the WAN connected, call `asusrouter_get_wan`. In the web UI, read the WAN page (WAN, Internet Connection)
and the Network Map's internet status: whether the WAN is connected, its connection type, and the uptime. Compare
`link_up`, `internet_up`, `connection_type`, `wan_unit`, and `uptime_seconds`. If dual WAN is configured, note which
unit the web UI shows as the one in use. Also write down `state`, `stop_reason`, and `no_physical_link`, and the three
raw values behind them (`wan{n}_state_t`, `wan{n}_sbstate_t`, and `wan{n}_auxstate_t` for the unit in use, from a
capture kept outside the repo).

**Confirms:** `link_up` is `true` and `internet_up` is `true` as the web UI shows a connected WAN, `connection_type` is
the web UI's connection type, `wan_unit` is the unit in use, and `uptime_seconds` matches the router's uptime. `state` is
`connected`, `stop_reason` is `none`, and `no_physical_link` is `false`, from raw values 2, 0, and 0.

**Contradicts:** `link_up` or `internet_up` is `false` while the web UI shows connected, `connection_type` is wrong, or
`wan_unit` is not the unit the web UI shows in use. Or `state` is anything but `connected`, `stop_reason` anything but
`none`, or `no_physical_link` `true`, while the web UI shows connected.

**Record:** AR-009 and AR-017, with step 19. On its own, this step records nothing.

**Result (2026-12-04):** confirmed. The WAN page showed automatic IP with no dual WAN, and the internet status was
connected; the payload had `link_up` and `internet_up` true, `connection_type` `dhcp`, `wan_unit` 0, and
`uptime_seconds` equal to the router's uptime. AR-009 waits on step 19.

**Reading (2026-12-22):** through the deployed server, after the WAN unit fields were added: `link_up` and `internet_up`
`true`, `state` `connected`, `stop_reason` `none`, and `no_physical_link` `false`. This is the server's own answer: the
web UI was not read and the raw values were not captured. AR-017 waits on this step and step 19.

### Step 19: WAN down, and failover when dual WAN is set up

**Verifies:** AR-009 (the down values, and the connecting and failed-over values), AR-017 (the down values).

**Kind:** needs a physical action, service interruption. The internet is down while it runs, and the router briefly
loses its WAN. The router and its LAN stay up, so the server can still read it.

**Do:** Unplug the WAN cable from the router. Wait about 40 seconds (the 30 second cache, and the router's own delay),
then call `asusrouter_get_wan` and `asusrouter_get_status`, and check the web UI's Network Map (internet status). Call
again every 30 seconds for a minute and a half, to catch a connecting state. Plug the cable back in, and call every 30
seconds until the web UI shows it connected, noting what appears on the way. If dual WAN is configured, repeat with the
second unit's cable (or take the primary down to see the failover) and read `wan_unit`. On every call, also write down
`state`, `stop_reason`, and `no_physical_link` with the raw `wan{n}_state_t`, `wan{n}_sbstate_t`, and
`wan{n}_auxstate_t` behind them, and compare them with what the web UI's WAN page and Network Map say (the web UI's
own wording for why it is disconnected, such as no cable, no response, or an authentication failure). This step does not change any
setting, so only the faults that happen on their own (an unplugged cable, an upstream outage) can be compared.

**Confirms:** With the cable out, `link_up` is `false` and `internet_up` is `false` (and `wan_down` shows in the status
warnings) and the web UI shows disconnected. After it is plugged back in, both return to `true` once the web UI shows it
connected, with `internet_up` possibly `false` for a short time while the router reconnects. With dual WAN, `wan_unit`
names the unit the web UI shows as in use. With the cable out, `no_physical_link` is `true` and `state` is not
`connected` (the raw values recorded), and `stop_reason` and `no_physical_link` agree with the web UI's reason. If
`link_internet` still reads 2 at that moment, `internet_up` is `false` anyway.

**Contradicts:** `link_up` or `internet_up` stays `true` with the cable out, `link_up` is `false` while the cable is in
and the web UI shows connected, or `wan_unit` names the wrong unit. Or `state`, `stop_reason`, or `no_physical_link`
disagrees with the web UI (for example `no_physical_link` `false` with the cable out, or a state named that the web UI
does not show), or a raw value fell outside the tables and came out as `unknown`.

**Record:** AR-009 and AR-017, with step 18: `hardware-verified` with the note saying what each state showed (including
whether a connecting state was seen, which raw values were seen, and whether dual WAN was tried), or
`hardware-contradicted` with the values seen. AR-017 stays `simulator-only` for the values that were never seen (only
the ones recorded are confirmed): say so in its note.

**Result (2026-12-04):** not run. The network was in use.

### Step 20: Firmware versions per node

**Verifies:** AR-007 (the online node case).

**Kind:** run now

**Do:** Restart the server (the firmware answer is cached for an hour), then call `asusrouter_get_firmware`. In the web
UI open Administration, Firmware Upgrade, and the AiMesh page, which list the router's and each node's firmware version
and whether an update is available. Compare each node's `current`, `update_available`, and `latest` with the web UI, and
`last_check_state` with the router's own check result.

**Confirms:** Each node's `current` is the version the web UI shows. Where the web UI says an update is available for a
node, `update_available` is `true` with `latest` set, and where it says up to date, `update_available` is `false`. `last_check_state` is
consistent with the router's own row (`no_update` when the router itself has none).

**Contradicts:** An update the web UI offers that the payload says is not available (or the reverse), or a `current`
that differs from the web UI.

**Record:** AR-007: with step 23 (the offline node, empty `newfwver` as unknown). It stays `simulator-only` until both
have results, or either contradicts.

**Result (2026-12-04):** confirmed for the online-node case, without the restart: more than an hour had passed since the
last call, so the answer was a fresh read. Both `current` versions were the strings the Firmware Upgrade page shows, the
page offered no update for either, and the payload had `update_available: false` and `latest: null` for both with
`last_check_state` `no_update`. Neither Check button was pressed. AR-007 waits on step 23.

### Step 21: A firmware update on offer

**Verifies:** AR-010.

**Kind:** deferred. The router showed no update on offer in the phase 0 captures, so this needs a time when the router
itself has one. Skip it when there is none, and say so.

**Do:** While the router's own firmware has an update on offer (the Firmware Upgrade page says so), restart the server
and call `asusrouter_get_firmware`. Then, after the update is installed (a separate maintenance task the owner does, not
part of this checklist), call it again. Optionally, restart the server, press Check on the Firmware Upgrade page, and
call the tool straight afterwards. Pressing Check is the one thing in this checklist that makes the router do
something: it contacts ASUS's update service and changes no setting. Skip it if you would rather not.

**Confirms:** With an update on offer, `last_check_state` is `update_available` and the router's own row has `latest`
set to the version the web UI offers; after the update, it is `no_update`. During a manual check, `checking` appears,
if you can catch it. `update_required` appears only for a forced update.

**Contradicts:** `no_update` with an update on offer, `update_available` when the web UI says up to date, or a value
that none of the four states describes.

**Record:** AR-010: `hardware-verified` or `hardware-contradicted`, saying which states were seen and which were not.
A state that was not seen leaves the claim `simulator-only`.

**Result (2026-12-04):** not run. Deferred: no update was on offer, and the optional manual check was skipped.

### Step 22: Re-pin after a firmware update

**Verifies:** AR-006.

**Kind:** deferred. It needs the router to install a firmware update, which the owner does as normal maintenance, not as
part of this checklist.

**Do:** Before the update, take the baseline in step 1 (the first eight hex digits of the fingerprint `doctor` prints).
After the update, with the pin unchanged, call any tool and run `mcp-server-asusrouter doctor`. In the browser, view the
router's certificate and read its fingerprint. Compare the new fingerprint with the old one and with the browser's.

**Confirms:** The fingerprint changed, `doctor` reports a mismatch with the new fingerprint, tools fail with
`tls_mismatch` showing it, and the new fingerprint matches the certificate in the browser. Re-pinning as the README
describes then makes `doctor --login` pass.

**Contradicts:** The fingerprint is the same after the update, so the pin kept working. Say which firmware versions it
stayed the same across.

**Record:** AR-006: `hardware-verified` or `hardware-contradicted` with the firmware versions before and after in the
`note` (no fingerprints). If contradicted, the README's re-pin section changes too.

**Result (2026-12-04):** not run. Deferred: no firmware update was installed. The baseline was taken in step 1.

### Step 23: A stale node, the next time it happens

**Verifies:** AR-002, AR-007 (an offline or stale node has no `newfwver`, which is "unknown", not "up to date").

**Kind:** deferred. It can only be done while the router reports a node offline and the node is alive, which happened
once. Do it as soon as `asusrouter_get_status` warns `stale_node`, before rebooting the node.

**Do:** Call `asusrouter_get_status`, `asusrouter_get_topology`, and `asusrouter_get_firmware`. In the web UI, the AiMesh
page shows the node offline. Check by hand whether the node is alive: its light, whether devices attached to it still
work, and whether its LAN port passes traffic. Then reboot the node by its power (or power cycle) and call the tools
again.

**Confirms:** The status has the `stale_node` warning and the node has `state: "stale"` with evidence (`port_link_up`,
`clients_attached`, and possibly `port_labels_blank`) while the node is alive, and after the reboot it is `online`. In
`asusrouter_get_firmware` the node's `update_available` is `null`, not `false`.

**Contradicts:** A node that is really dead (no light, no clients, no link) reported `stale`, a node that is alive but
reported `offline`, or a stale node reported as up to date.

**Record:** AR-002: `hardware-verified` or `hardware-contradicted` with what the evidence was and what fixed it. AR-007:
this is its offline-node half, recorded with step 20.

**Result (2026-12-04):** not run. Deferred: no node was stuck.

### Step 24: The client list hook against the client page

**Verifies:** AR-016.

**Kind:** run now for the comparison; deferred for the stub itself, unless this firmware serves one. It sends the router
two reads the server is allowed to make and changes nothing.

**Do:** On the server's host, save this as `compare_clients.py`. It logs in as the server does, reads
`update_clients.asp` and the `get_clientlist` hook one after the other, logs out, and prints counts and field names
only, never a MAC, a name, or an address.

```python
import asyncio
import re

from asusrouter_mcp.client import RouterClient
from asusrouter_mcp.config import load_config
from asusrouter_mcp.errors import RouterError
from asusrouter_mcp.parse import parse_clientlist_hook, parse_update_clients


async def main():
    client = RouterClient(load_config())
    try:
        page = await client.read("update_clients.asp")
        hook = await client.read_hook([("get_clientlist", "")])
    finally:
        await client.close()
    assigned = bool(re.search(r"\boriginData\s*=", page))
    print("page: marker", "httpApi.hookGet" in page, "| assigns originData", assigned, "| length", len(page))
    found = {}
    for name, parse, body in (("page", parse_update_clients, page), ("hook", parse_clientlist_hook, hook)):
        try:
            found[name] = parse(body)
            print(f"{name}: {len(found[name])} records")
        except RouterError as err:
            print(f"{name}: {type(err).__name__}")
    for name, records in found.items():
        fields = {field for record in records.values() for field in record}
        needed = {"isOnline", "isWL", "isGN", "rssi", "curRx", "curTx"}
        print(f"{name}: {len(fields)} fields, missing {sorted(needed - fields)}")
    if len(found) < 2:
        return
    a, b = found["page"], found["hook"]
    print("only in page:", len(a.keys() - b.keys()), "| only in hook:", len(b.keys() - a.keys()))
    both = a.keys() & b.keys()
    print("records with different fields:", sum(a[mac].keys() != b[mac].keys() for mac in both))
    different = {}
    for mac in both:
        for field in a[mac].keys() & b[mac].keys():
            if a[mac][field] != b[mac][field]:
                different[field] = different.get(field, 0) + 1
    print("fields whose values differ, and in how many records:", different)


asyncio.run(main())
```

Run it with the server's virtualenv and settings, the way the README runs `doctor` on the server's host, with
`python compare_clients.py` in place of `python -m asusrouter_mcp doctor`. If the page is a stub (`page:
ClientListStub`), also call `asusrouter_list_clients` and compare it with the web UI's client list, as in step 9.

**Confirms:** With data in the page: both sides have records, the same MACs (one or two may come or go between the two
reads), no record has different fields, nothing is missing, and only values that move from one second to the next differ
(`rssi`, `curRx`, `curTx`, and the like), not `isWL` or `isGN`. That confirms the hook half only. With a stub: the page
line says marker `True` and assigns originData `False`, the hook has records with nothing missing, and
`asusrouter_list_clients` matches the web UI's list.

**Contradicts:** The hook has no records (`hook: ParseFailed`, or the script stops with an error naming `appGet.cgi`), a
field is missing or named differently, or `isOnline`, `isWL`, or `isGN` disagree across many records. Or the page
carries no data and is not recognised (`page: ParseFailed`): note the two values on the page line, since a stub that
also assigns `originData` is one the server refuses today.

**Record:** AR-016: `hardware-contradicted` if either half fails, with the marker, field, or shape that was different in
the `note`. `hardware-verified` only once a stub has been seen; until then the claim stays `simulator-only`, with what
the comparison showed in the `note`.
