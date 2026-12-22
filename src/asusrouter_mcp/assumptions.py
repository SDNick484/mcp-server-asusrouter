"""Every router behaviour this server relies on that is not yet confirmed on hardware, and its status.

Why a registry instead of comments: a comment saying "unverified" is easy to miss and never goes away. Here each
claim has an id (``AR-nnn``) that the code and tests cite next to where they depend on it (``ASSUMPTION AR-001``),
and ``HARDWARE_VALIDATION.md`` cites in the step that confirms it. ``tests/test_assumptions.py`` fails if they drift
apart.

The phase 0 spike (read-only, on a ZenWiFi BT8 router, firmware 3.0.0.6.102.58601, with one ZenWiFi BD5 node on
ethernet backhaul, 3.0.0.6.102_58395) observed several of these once. One observation is not a verification: every
claim stays ``simulator-only`` until the hardware pass records a result. To record one, change ``status`` to
``hardware-verified`` (or ``hardware-contradicted``, saying what was seen in ``note``) and commit it.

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
    ),
    Assumption(
        "AR-004",
        "isGN identifies guest-network clients (empty on the main network, the guest slot otherwise); the "
        "connection-key suffix (2G_1, 5G_2) does not.",
        "Phase 0 captures: isGN is empty for every main-network client (sdn_type MAINFH) and 2 for the clients on "
        "the slot 2 guest network (sdn_type LEGACY); it is never 1. The library reads the suffix as a guest index.",
        "medium",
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
    ),
    Assumption(
        "AR-008",
        "The AiMesh node list in the onboarding answer (get_cfg_clientlist) puts the router first.",
        "Phase 0 captures: the router is the first record in both. Used only to name the router when neither "
        "lan_hwaddr nor label_mac matches a listed node; the router's own MAC is what normally tells them apart.",
        "low",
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
        "any other value means wireless; and a record that says offline (isOnline 0) beats being listed under a node.",
        "Phase 0 captures: every node MAC matched the AiMesh list, and clients behind a plain switch were credited "
        "to the router. In the fixtures a few online wired clients are in no node list, one client is listed under "
        "both the router (wired_mac) and a node (2G_2), and one client listed under a node has isOnline 0. Which "
        "side the router means in each case has not been checked against a client at a known place.",
        "low",
    ),
    Assumption(
        "AR-012",
        "curRx and curTx in a client record are the current receive and transmit rates of its wireless link, but "
        "their unit and direction (the client's or the node's) are not known, so the payload passes them through as "
        "rx_rate and tx_rate and states no unit.",
        "Phase 0 captures: wireless records carry curRx and curTx as numbers such as 432 and 288 (empty for wired "
        "clients). The library and the router's UI were not consulted for the unit.",
        "low",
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
)

BY_ID = by_id(ASSUMPTIONS)


def unverified() -> list[Assumption]:
    """Not yet checked on hardware: what the code relies on from the spike and the library alone."""
    return _unverified(ASSUMPTIONS)


def contradicted() -> list[Assumption]:
    """Checked on hardware and found wrong; the code no longer relies on them."""
    return _contradicted(ASSUMPTIONS)
