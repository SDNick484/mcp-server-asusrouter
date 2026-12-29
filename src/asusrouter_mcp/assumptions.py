"""Every router behaviour this server relies on that is not yet confirmed on hardware, and its status.

Why a registry instead of comments: a comment saying "unverified" is easy to miss and never goes away. Here each
claim has an id (``AR-nnn``) that the code and tests cite next to where they depend on it (``ASSUMPTION AR-001``),
and ``HARDWARE_VALIDATION.md`` (or, for what only a write relies on, ``HARDWARE_VALIDATION_WRITES.md``) cites in the
step that confirms it. ``tests/test_assumptions.py`` fails if they drift
apart.

The phase 0 spike (read-only, on a ZenWiFi BT8 router, firmware 3.0.0.6.102.58601, with one ZenWiFi BD5 node on
ethernet backhaul, 3.0.0.6.102_58395) observed several of these once. One observation is not a verification: a claim
stays ``simulator-only`` until a hardware pass records a result. To record one, change ``status`` to
``hardware-verified`` (or ``hardware-contradicted``, saying what was seen in ``note``) and commit it.

The hardware pass of 2026-12-04 ran ``HARDWARE_VALIDATION.md`` steps 1 to 4, 6 to 9, 13 to 16, 18, and 20 on the same
pair of devices at the same firmware, with the six tools called through the deployed server and each answer compared
with the router's web UI. It verified AR-001, AR-003, AR-004, AR-012, and AR-013. Every ``note`` below that names
that date refers to that run. A ``note`` on a ``simulator-only`` entry says what part was seen and what is still
missing; it is not a verification.

Confidence is about the claim, judged from its source:
  high   - read directly in the router's own output, consistently, across both captures
  medium - observed once, or read in the library's source, but may depend on model, firmware, or timing
  low    - inferred; nothing observed confirms it
"""

from __future__ import annotations

from .registry import Assumption, by_id
from .registry import contradicted as _contradicted
from .registry import unverified as _unverified

ASSUMPTIONS: tuple[Assumption, ...] = (
    Assumption(
        "AR-001",
        "re_path=16 with empty wireless parent fields (pap2g, pap5g, pap6g, papmlo) means the node uses ethernet "
        "backhaul.",
        "Phase 0 spike: the one BD5 node, wired to the router, showed re_path=16 and no parent fields while healthy. "
        "Other re_path values have not been seen on hardware (see AR-015 for the ones the library decodes).",
        "medium",
        status="hardware-verified",
        note=(
            "ZenWiFi BT8 router with one ZenWiFi BD5 node on cable, firmware 3.0.0.6.102_58601 and "
            "3.0.0.6.102_58395, 2026-12-04: the AiMesh page showed the node's uplink as ethernet, and the payload "
            "had backhaul ethernet with re_path 16, state online, and no evidence. No wireless backhaul node exists, "
            "so other re_path values are still unseen (step 5)."
        ),
    ),
    Assumption(
        "AR-002",
        "A node the router reports offline while a port link is up on it, or clients are attached under it, is alive "
        "with its management services down (stale), not powered off.",
        "Phase 0 spike: observed once (the stale_node capture): online=0, re_path=0, blank port labels, LAN link up, "
        "wireless clients still attached, and every TCP port on the node closed. A node reboot fixed it.",
        "medium",
    ),
    Assumption(
        "AR-003",
        "wl{n}_nband gives a radio's true band: 2 = 2.4 GHz, 1 = 5 GHz, 4 = 6 GHz.",
        "Phase 0 spike: the BT8 (interfaces ra0, rai0, rax0) reports 2, 1, 4 for its 2.4, 5, and 6 GHz radios while "
        "the library labels them 2ghz, 5ghz, 5ghz2. The same values are the Broadcom convention.",
        "medium",
        status="hardware-verified",
        note=(
            "ZenWiFi BT8 router with one ZenWiFi BD5 node on cable, firmware 3.0.0.6.102_58601 and "
            "3.0.0.6.102_58395, 2026-12-04: the three radios read 2.4 GHz, 5 GHz, and 6 GHz, the bands the web UI "
            "names for them."
        ),
    ),
    Assumption(
        "AR-004",
        "isGN identifies guest-network clients (empty on the main network, the guest slot otherwise); the "
        "connection-key suffix (2G_1, 5G_2) does not.",
        "Phase 0 captures: isGN is empty for every main-network client (sdn_type MAINFH) and 2 for the clients on "
        "the slot 2 guest network (sdn_type LEGACY); it is never 1. The library reads the suffix as a guest index.",
        "medium",
        status="hardware-verified",
        note=(
            "ZenWiFi BT8 router with one ZenWiFi BD5 node on cable, firmware 3.0.0.6.102_58601 and "
            "3.0.0.6.102_58395, 2026-12-04: the web UI's guest network page listed 10 clients and the payload "
            "flagged the same 10 as guests, 8 on 2.4 GHz and 2 on 5 GHz, all on guest slot 2, one of them attached "
            "to the node; every other client read as not a guest."
        ),
    ),
    Assumption(
        "AR-005",
        "An API session coexists with web UI and ASUS app sessions from any IP, in both directions: neither logs the "
        "other out.",
        "Phase 0 spike: one API session stayed valid for 15 minutes alongside a second API login, the web UI, and "
        "the app (login and logout) from another IP.",
        "medium",
    ),
    Assumption(
        "AR-006",
        "The router regenerates its HTTPS certificate on a firmware update, so the pinned fingerprint needs "
        "refreshing after one.",
        "Inferred from how stock ASUSWRT creates its self-signed certificate; not observed across an update.",
        "low",
    ),
    Assumption(
        "AR-007",
        "A node's newfwver and detect_firmware.asp agree on whether an update is available.",
        "Phase 0 captures: the router's newfwver is empty and webs_state_flag is 0 (no update) in both; the node's "
        "newfwver names a newer build when it is online and is empty when it is stale. detect_firmware.asp has "
        "no per-node field, so agreement for nodes is not yet shown.",
        "low",
        note=(
            "ZenWiFi BT8 router with one ZenWiFi BD5 node on cable, firmware 3.0.0.6.102_58601 and "
            "3.0.0.6.102_58395, 2026-12-04: step 20 only: both nodes online, the Firmware Upgrade page offered no "
            "update for either and showed the same versions as the payload, which had update_available false for "
            "both. The offline-node half (step 23) has not been seen."
        ),
    ),
    Assumption(
        "AR-008",
        "The AiMesh node list in the onboarding answer (get_cfg_clientlist) puts the router first.",
        "Phase 0 captures: the router is the first record in both. Used only to name the router when neither "
        "lan_hwaddr nor label_mac matches a listed node; the router's own MAC is what normally tells them apart.",
        "low",
        note=(
            "ZenWiFi BT8 router with one ZenWiFi BD5 node on cable, firmware 3.0.0.6.102_58601 and "
            "3.0.0.6.102_58395, 2026-12-04: step 4: the router's row carried the web UI's LAN MAC, so the router was "
            "named by lan_hwaddr and this fallback never ran. The tool sorts the router first whatever the raw order "
            "is, so the raw order could not be seen from its answer."
        ),
    ),
    Assumption(
        "AR-009",
        "The WAN state values mean what the asusrouter library says: link_wan (link_wan1 for unit 1) equal to 1 is "
        "the WAN port link up, link_internet equal to 2 is the internet reachable, and get_wan_unit names the unit "
        "in use.",
        "Phase 0 captures: one router with unit 0 in use and up showed link_wan 1, link_internet 2, and "
        "get_wan_unit 0. A down, connecting, or failed-over WAN was not captured, so the other values are the "
        "library's reading only.",
        "medium",
        note=(
            "ZenWiFi BT8 router with one ZenWiFi BD5 node on cable, firmware 3.0.0.6.102_58601 and "
            "3.0.0.6.102_58395, 2026-12-04: step 18 only: with the WAN connected (automatic IP, no dual WAN) the "
            "payload had link_up and internet_up true, dhcp, and unit 0. The down, connecting, and failed-over "
            "values (step 19) were not checked."
        ),
    ),
    Assumption(
        "AR-010",
        "In detect_firmware.asp, webs_state_flag 0 means no update is on offer and a non-zero value (1, or 2 for a "
        "forced one) means one is; webs_state_update 0 means a check is running.",
        "The asusrouter library's enums for these fields (WebsFlag, WebsUpdate); never seen during an actual update. "
        "Phase 0 captures: webs_state_flag is 0 and webs_state_update is 1 in both, with no update on offer.",
        "low",
    ),
    Assumption(
        "AR-011",
        "Where a client is attached is resolved from the router's lists and the client's own record: an online wired "
        "client that is in no node's list is on the router (taken as the first node of the onboarding list); a "
        "client listed under two nodes is where its record puts it (amesh_papMac, then isWL); isWL 0 means wired and "
        "any other value means wireless; a record that says offline (isOnline 0) beats being listed under a node; and "
        "a MAC listed under a node with no record of its own is not counted as online.",
        "Phase 0 captures: every node MAC matched the AiMesh list, and clients behind a plain switch were credited "
        "to the router. In the fixtures a few online wired clients are in no node list, one client is listed under "
        "both the router (wired_mac) and a node (2G_2), and one client listed under a node has isOnline 0. Which "
        "side the router means in each case has not been checked against a client at a known place.",
        "low",
        note=(
            "ZenWiFi BT8 router with one ZenWiFi BD5 node on cable, firmware 3.0.0.6.102_58601 and "
            "3.0.0.6.102_58395, 2026-12-04: steps 9 and 13: every client the web UI's client list showed had the "
            "same wired or wireless type, band, and node in the payload (about 50 clients, 6 of them on the node), "
            "wired rows had no band, and no wireless row lacked one. Three wired clients plugged in during the pass "
            "were credited to the router, as the web UI showed. A wired client on a node's port (step 10), a client "
            "moving between nodes (step 11), and a client going offline (step 12) have not been checked. "
            "The web UI's list left out one MAC with no record, listed as wired; one listed under a radio (the "
            "fixtures have one) has not been compared."
        ),
    ),
    Assumption(
        "AR-012",
        "curRx and curTx in a client record are the current rates of its wireless link in megabits per second, seen "
        "from the node: curTx is the node's transmit rate to the client and curRx its receive rate from the client. "
        "The payload passes them through as rx_rate and tx_rate and states no unit.",
        "Phase 0 captures: wireless records carry curRx and curTx as numbers such as 432 and 288 (empty for wired "
        "clients). The library and the router's UI were not consulted for the unit.",
        "low",
        status="hardware-verified",
        note=(
            "ZenWiFi BT8 router with one ZenWiFi BD5 node on cable, firmware 3.0.0.6.102_58601 and "
            "3.0.0.6.102_58395, 2026-12-04: the web UI's client list labels the same two numbers as Tx and Rx rates "
            "in Mbps, and its Tx equals tx_rate. One 5 GHz client's own link report (receive about 720, transmit "
            "about 144 Mbit/s) put tx_rate (648) on the client's receive side and rx_rate (144 to 216) on its "
            "transmit side. Wired rows had both null. One client on one band was compared with its own reading."
        ),
    ),
    Assumption(
        "AR-013",
        "On an AiMesh router, wl{n} is the hidden backhaul network and wl{n}.1 is the network clients see, which "
        "the router node's ap*_ssid_fh in onboarding also names; wl_ifnames lists the interfaces in radio unit "
        "order.",
        "Phase 0 captures: wl{n}_closed is 1 and wl{n}_ssid equals the node's backhaul ap*_ssid; wl{n}.1_ssid "
        "equals ap*_ssid_fh and the SSID the main-network clients (sdn_type MAINFH) report; the guest clients "
        "(isGN 2) report the SSID of slot 2. wl_ifnames reads ra0 rai0 rax0 for units 0 to 2, matching nband 2, 1, 4.",
        "medium",
        status="hardware-verified",
        note=(
            "ZenWiFi BT8 router with one ZenWiFi BD5 node on cable, firmware 3.0.0.6.102_58601 and "
            "3.0.0.6.102_58395, 2026-12-04: each radio's ssid was hidden and not listed as a network in the web UI, "
            "and fronthaul_ssid was the name the web UI shows for that band, on all three radios. The interface "
            "names and their unit order were not read from the web UI and are unchecked."
        ),
    ),
    Assumption(
        "AR-014",
        "Raw radio settings read as follows: wl{n}_bw is the router's own width code (not translated to MHz); "
        "wl{n}_channel 0 is auto; wl{n}.{m}_expire is seconds, 0 meaning no expiry; wl{n}.{m}_lanaccess on means "
        "the guest network can reach the LAN; clients per band are the router node's own attachments under the "
        "2G, 5G, and 6G connection keys, with the router first in the onboarding node list.",
        "Phase 0 captures show bw 2 on 2.4 GHz and 1 on 5 and 6 GHz, channel 0 on 6 GHz, and expire 0 and "
        "lanaccess off on every slot; no non-zero expiry or lanaccess on has been seen. The rest follows ASUSWRT "
        "convention and the shape of get_allclientlist.",
        "low",
        note=(
            "ZenWiFi BT8 router with one ZenWiFi BD5 node on cable, firmware 3.0.0.6.102_58601 and "
            "3.0.0.6.102_58395, 2026-12-04: step 8, in part: channel was null exactly where the web UI said Auto (6 "
            "GHz) and a number where it was fixed; width 2 was 40 MHz on 2.4 GHz and width 1 was the widest "
            "automatic setting on 5 GHz (20/40/80/160 MHz) and on 6 GHz (20/40/80/160/320 MHz); clients per band "
            "matched the router node's (20, 5, and 1). No guest network had a time limit or LAN access, so expire "
            "and lanaccess are unchecked."
        ),
    ),
    Assumption(
        "AR-015",
        "Beyond re_path 16: re_path 1, 32, and 64 are ethernet, 2 is 2.4 GHz, 4, 6, 8, and 10 are 5 GHz, 128 is "
        "6 GHz, and 512 is an MLO backhaul; rssi2g, rssi5g, and rssi6g are the node's uplink signal in dBm on the "
        "band its backhaul uses; a node's wired_port.wan_port.*.link_rate letter is its cable uplink rate (t 10, M "
        "100, G 1000, Q 2500, F 5000, T 10000 Mbps, X down); and the parent is the node whose ap{band} equals this "
        "node's pap{band}, or whose wired_mac lists this node.",
        "The asusrouter library's source: 1.21.4, asusrouter.modules.endpoint.onboarding lines 38 to 49 (re_path "
        "tables), and 2.0.2, asusrouter.modules.aimesh.topology lines 358 to 498 (the same tables plus 512, rssi, "
        "and parent matching) and asusrouter.modules.ports.legacy lines 33 to 41 (the letter codes). Phase 0 saw "
        "only re_path 16 and 0, an empty rssi on every node, and link_rate G on the wired node, whose parent is "
        "the router, whose wired_mac lists it. The library's rule that re_path 8 is the second 5 GHz radio on a "
        "tri-band router is not applied.",
        "low",
    ),
    Assumption(
        "AR-016",
        "Firmware that no longer puts the client list in update_clients.asp serves a page there that contains "
        "httpApi.hookGet and assigns no originData, and answers the appGet.cgi hook get_clientlist, called with no "
        "argument, with an object under that name from client MAC to record (beside keys that are not MACs, such as "
        "maclist). Those records carry the same fields with the same meanings as the page's fromNetworkmapd, in "
        "particular isOnline, isWL, isGN, rssi, curRx, and curTx.",
        "The asusrouter library's source, not an observation: 1.21.4, asusrouter.modules.endpoint.update_clients "
        "lines 28 to 48 (the marker, and the hook's object used as fromNetworkmapd), and 2.0.3, "
        "asusrouter.modules.clients.source and translate (the hook is its only client source, read by the same field "
        "names). The absence of originData is this server's own condition. The library does not say which firmware "
        "serves the stub. The captured firmware serves data in the page, and the captures hold no answer from the "
        "hook, so the simulator's stub page and hook answer (hook_fallback) are synthetic.",
        "low",
    ),
    Assumption(
        "AR-017",
        "The unit in use's own state tells why the WAN is down, as the asusrouter library reads it: wan{n}_state_t "
        "0 initializing, 1 connecting, 2 connected, 3 disconnected, 4 stopped, 5 disabled, 6 stopping; "
        "wan{n}_sbstate_t (the stop reason) 0 none, 1 PPP no response, 2 PPP authentication failed, 3 DHCP "
        "deconfigured, 4 invalid IP address, 5 manual, 6 system error, 7 IP and gateway conflict, 8 meter limit, 9 "
        "PIN code error, 10 PPP lack of activity, 11 data limit, 12 USB scan; wan{n}_auxstate_t 0 none, 1 no "
        "physical link, 2 no internet activity. A unit is connected when its state is connected, its stop reason "
        "is none, and its auxiliary state is not no physical link, and link_internet 2 alone does not make the "
        "internet up because it can be stale.",
        "The library's tables and rule (asusrouter 2.0.2, modules.common.wan and modules.wan.source, which cites "
        "the firmware web UI's own rule). Phase 0 captures: unit 0 in use and up showed state 2, stop reason 0, and "
        "auxiliary state 0 (unit 1 was not in use and showed state 4). No other value, and no down, connecting, or "
        "failed-over WAN, was captured.",
        "low",
    ),
    Assumption(
        "AR-018",
        "A change is one POST to the endpoint writes.py names, with the session cookie, whose percent-encoded body is "
        "one compact JSON object: the mode, the service to run, and the settings to save, every value as text. The "
        "router saves the settings, runs the service, and answers a JSON object whose run_service repeats the service "
        "it accepted, with restart_needed_time as its estimate in seconds. Another service named there, or none and a "
        "false modify, is a refusal. A mode without a service names none.",
        "The asusrouter library's source, not an observation. 2.0.3, the version this server pins, builds this body "
        "(asusrouter.modules.endpoint build_push_request, lines 191 to 204) and reads this answer "
        "(asusrouter.modules.service.action read_service_result, lines 134 to 168). 1.21.4 sent the same fields to the "
        "same endpoint as Python's text form, single quotes and the mode last (asusrouter.asusrouter "
        "async_api_command, lines 519 to 533, and asusrouter.modules.service async_call_service, lines 15 to 79). JSON "
        "is the form a strict parser and a lenient one can both read, but neither source says which the router has. "
        "Both versions send some values as numbers, where this server always sends text: unconfirmed too. An answer "
        "without run_service is a failure to 1.21.4 and mostly a success to 2.0.3, so it is taken for neither. No "
        "change has ever been sent to a router by this server.",
        "medium",
    ),
    Assumption(
        "AR-019",
        "A setting that was taken reads back with its new value through nvram_get within 10 seconds of the change (the "
        "read-backs come 1, 4, and 10 seconds after it), and one that was not reads back with its old value. The "
        "read-back shows that the setting was saved, not that the service behind it finished restarting.",
        "Inferred from the library, which waits 5 seconds or the router's own estimate before it trusts a new state "
        "(asusrouter 1.21.4, asusrouter.modules.service lines 65 to 70, and 2.0.3, asusrouter.modules.service.action "
        "lines 150 to 153). For the LEDs, 2.0.3 polls for 3 seconds, because led_val reads blank for a moment "
        "(asusrouter.modules.led.action lines 32 to 35). Nothing observed confirms it.",
        "low",
    ),
    Assumption(
        "AR-020",
        "One client's internet access is blocked by its entry in the parental control rules: MULTIFILTER_MAC, "
        "MULTIFILTER_DEVICENAME, MULTIFILTER_ENABLE, and MULTIFILTER_MACFILTER_DAYTIME_V2, parallel lists joined "
        "with > (nvram_get may answer > and < as &#62 and &#60), where ENABLE 2 blocks at all times, 0 keeps the "
        "entry and does nothing, and 1 follows the schedule. A block is in force only while MULTIFILTER_ALL is 1, and "
        "MULTIFILTER_BLOCK_ALL 1 blocks every device. The four lists, with MULTIFILTER_ALL when it has to be switched "
        "on, can be saved in one request that runs restart_firewall, and the router then reads them back as sent. It "
        "takes at least 16 entries and 128 schedule windows in all.",
        "The asusrouter library's source, not an observation. 2.0.3: the keys, the list form, and the master switch "
        "(asusrouter.modules.parental_control.schedule.source lines 31 to 37 and 173 to 190), the types "
        "(asusrouter.modules.common.parental_control lines 26 to 28), the &#60 and &#62 encoding "
        "(asusrouter.tools.readers.nvram_list), restart_firewall, keeping an entry's name and schedule when only its "
        "type changes, a new entry appended with the MAC as its name, the default schedule, and the limits of 16 and "
        "128 (asusrouter.modules.parental_control.schedule.action and timemap). 1.21.4 reads and writes the same four "
        "keys, types, and service (asusrouter.modules.parental_control). Neither says in so many words that a block "
        "needs MULTIFILTER_ALL 1: it is inferred from 2.0.3 calling it the rules engine's master and the internet "
        "mode master-gated. Both send the switch on its own, never with the lists. The limits are the library's "
        "fallback, not this router's own. No rule or switch has been read from or written to a router by this server.",
        "low",
    ),
    Assumption(
        "AR-022",
        "Firmware that has mtlancfg in rc_support and entries in sdn_rl keeps its guest networks as network profiles. "
        "An entry is index, type, on or off, two other columns, AP group number, and more, separated by > and led by "
        "<, which nvram_get may encode as &#62 and &#60. A guest network is of the type Guest or LEGACY, and "
        "apg{n}_ssid is its name, the one its wl{u}.{s} slots have. Saving the whole list with that entry's flag "
        "changed, and apg{n}_enable, and running restart_wireless and restart_sdn with the entry's index, switches it "
        "on all its bands and on the AiMesh nodes, changes no other network, and restarts the radios. An empty sdn_rl "
        "and no mtlancfg mean the older per band settings.",
        "The asusrouter library's source, 2.0.3: the choice of family (asusrouter.modules.network.source lines 32 to "
        "52), the columns, types, and request (asusrouter.modules.network.sdn lines 37 to 44, 94 to 121, and 313 to "
        "343), and the encoded separators (asusrouter.tools.readers.nvram_list). It reads mtlancfg from the "
        "get_ui_support hook, and from rc_support only on old firmware; this server reads rc_support, because the hook "
        "is not on its read allowlist. 1.21.4 does not know network profiles. Phase 0 captures (3.0.0.6.102): the "
        "client records name a profile index and type (MAINFH 3, 4, and 5, and LEGACY 1 for the guests), so that "
        "firmware has profiles, but sdn_rl, rc_support, and apg{n} settings were not captured. That a LEGACY profile "
        "has an AP group of its own is the library's reading. That the nodes follow is inferred. No guest network has "
        "ever been switched by this server.",
        "low",
    ),
    Assumption(
        "AR-024",
        "The router's LED switch is the nvram setting led_val, 0 for off and 1 for on, and saving it and running "
        "start_ctrl_led switches the router's own LEDs. Where the router's own entry in get_cfg_clientlist has "
        "config.ctrl_led.led_val, that is the state the AiMesh page last set, with the same two values, and it follows "
        "a change made through the setting. A blank value is passing and gone within the read-backs. Whether a change "
        "reaches the AiMesh nodes' LEDs is not assumed either way.",
        "The asusrouter library's source, not an observation. 2.0.3: the key is nvram led_val "
        "(asusrouter.modules.nvram.enums line 134), the service start_ctrl_led (asusrouter.modules.common.command line "
        "102), led_val reads blank for a moment after a change (asusrouter.modules.led.action lines 32 to 35), and the "
        "AiMesh page switches the LED in the mesh config only, leaving the setting on the previous state, so the mesh "
        "config is preferred when reading (asusrouter.modules.led.source lines 44 to 77, and "
        "asusrouter.modules.aimesh.topology line 658). 1.21.4 sends the same key and service (asusrouter.modules.led "
        "lines 20 to 36) but reads the setting alone (asusrouter.modules.endpoint.hook lines 121 to 125). The captured "
        "AiMesh list carried led_val 1 in both entries. No LED change has been seen.",
        "low",
    ),
    Assumption(
        "AR-026",
        "The primary WAN's port forwards are one nvram text, vts_rulelist: one <name>external>ip>internal>protocol>"
        "source row per rule, with TCP, UDP, BOTH, or OTHER as the protocol, one range written low:high, several "
        "external entries separated by commas, an empty internal port meaning the same port numbers, and an empty "
        "source meaning anyone. nvram_get may spell < and > as &#60 and &#62. Saving the whole text back and running "
        "restart_firewall puts exactly those rules into effect while vts_enable_x is 1, and none while it is 0. "
        "lan_ipaddr and lan_netmask are the router's own address and the mask of its main LAN.",
        "The asusrouter library's source, not an observation. 2.0.3: the keys, including vts1_rulelist for the second "
        "WAN, which this server leaves alone, and lan_ipaddr (asusrouter.modules.nvram.enums lines 120 and 152 to "
        "155); the columns, the protocols, and a row with no trailing separator after the source "
        "(asusrouter.modules.port_forwarding.source lines 35 to 43 and 178 to 200); restart_firewall with the whole "
        "list (port_forwarding.action lines 222 to 260); both spellings of the separators "
        "(asusrouter.tools.readers.nvram_list lines 9 to 15). 1.21.4 writes a row with one more, empty, column "
        "(asusrouter.tools.legacy lines 11 to 46) and reads older rows that lack trailing empty ones "
        "(asusrouter.modules.endpoint.hook lines 376 to 409). This server writes a new row the 2.0.3 way and keeps "
        "the others as they are. Neither version says that a range is written low:high, that commas separate entries, "
        "what an empty internal port or source does, or names lan_netmask: those come from general knowledge of "
        "ASUSWRT. 2.0.3 also drops the bytes 0 to 9 from any answer before reading it (asusrouter.tools.readers.raw "
        "lines 16 and 62), so one stored in a rule name would not survive a rewrite. No rule list has been "
        "captured from a router.",
        "low",
    ),
    Assumption(
        "AR-028",
        "The service reboot, run with the ordinary apply mode and no other field, restarts the router and no AiMesh "
        "node. Its time since boot (uptimeStr in ajax_status.xml, uptime_seconds in the status) then starts again from "
        "zero. Whether the router answers the request before it goes down, and how long it is gone, is not known.",
        "The asusrouter library's source, not an observation: 2.0.3, asusrouter.modules.common.command line 64 "
        "(REBOOT) and asusrouter.modules.service.action lines 46 to 53, and 1.21.4, asusrouter.modules.system line 83 "
        "(commented as the router's own restart). That no node restarts with it is read from the separate mesh mode "
        "(AR-029), and nothing says it outright. The library allows 30 seconds before its first question and 300 in "
        "all (2.0.3, asusrouter.asusrouter lines 94 to 97), which is its choice and not a measured time. The fake "
        "router in the tests takes the request and stays up.",
        "medium",
    ),
    Assumption(
        "AR-029",
        "The mode device_reboot, with no service and a device_list of one node's MAC in upper case with colons, "
        "restarts that node and nothing else. A node that can be restarted this way has bit 0 of capability 2 set in "
        "its onboarding record.",
        "The asusrouter library's source, not an observation: 2.0.3, asusrouter.modules.aimesh.action lines 38 to 48 "
        "and the request at its end (the mode, the list, and the feature it checks first), "
        "asusrouter.modules.aimesh.capability (capability 2, bit 0), and asusrouter.modules.common.command line 29, "
        "which says that the same mode without a list restarts the router and all nodes. 1.21.4 sends the same two "
        "fields (asusrouter.modules.system lines 173 to 195) and does not check the capability. Both captures show "
        "capability 2 as 1 for the router and the node. No answer to this request was captured.",
        "medium",
    ),
    Assumption(
        "AR-030",
        "Open question: whether a node restart (AR-029) reaches a node in the stale or offline state. The server takes "
        "neither answer for granted and says so in the preview. It does rely on the request being harmless: that a "
        "router that cannot reach the node restarts nothing else instead.",
        "Nothing observed. The node's sync port was closed when it was stuck (spec section 11), and the router may "
        "need it to pass the request on. asusrouter 2.0.3 does not send a restart for a node the router reports "
        "offline (asusrouter.modules.aimesh.action, _is_eligible), without saying why; 1.21.4 does not check.",
        "low",
    ),
)

BY_ID = by_id(ASSUMPTIONS)


def unverified() -> list[Assumption]:
    """Not yet checked on hardware: what the code relies on from the spike and the library alone."""
    return _unverified(ASSUMPTIONS)


def contradicted() -> list[Assumption]:
    """Checked on hardware and found wrong; the code no longer relies on them."""
    return _contradicted(ASSUMPTIONS)
