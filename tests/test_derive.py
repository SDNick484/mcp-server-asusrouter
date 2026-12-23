"""derive.py: band labels, client names and their source, the guest flag, backhaul, and stale-node evidence."""

from __future__ import annotations

import pytest

from asusrouter_mcp.derive import (
    backhaul_details,
    band_from_connection_key,
    band_from_nband,
    decode_backhaul,
    is_guest,
    name_and_source,
    node_state,
)
from tests.fixtureset import SETS, bundle

# --- bands -----------------------------------------------------------------------------------------------------


def test_bands_from_nband():
    # ASSUMPTION AR-003: wl{n}_nband 2 = 2.4 GHz, 1 = 5 GHz, 4 = 6 GHz.
    assert [band_from_nband(v) for v in ("2", "1", "4", "")] == ["2.4GHz", "5GHz", "6GHz", None]


@pytest.mark.parametrize("value", ["3", "0", "16", "x", "5", None])
def test_unknown_nband_is_none_never_guessed(value):
    assert band_from_nband(value) is None


def test_nband_ignores_padding():
    assert band_from_nband(" 1 ") == "5GHz"


def test_fixture_radios_are_2_5_6_ghz_by_nband_not_by_index():
    # The library calls the BT8's third radio 5ghz2; nband says 6 GHz.
    wlan = bundle("healthy").hook_wlan
    assert [band_from_nband(wlan[f"wl{n}_nband"]) for n in range(4)] == ["2.4GHz", "5GHz", "6GHz", None]


@pytest.mark.parametrize(
    "key,band",
    [("2G_1", "2.4GHz"), ("2G_2", "2.4GHz"), ("5G_1", "5GHz"), ("5G_2", "5GHz"), ("6G_1", "6GHz")]
    + [("wired_mac", None), ("", None), ("60G_1", None), ("5G", "5GHz")],
)
def test_band_from_connection_key(key, band):
    assert band_from_connection_key(key) == band


@pytest.mark.parametrize("set_name", SETS)
def test_every_attached_connection_key_is_known(set_name):
    keys = {key for node in bundle(set_name).onboarding["attached"].values() for key in node}
    assert keys and all(band_from_connection_key(k) or k == "wired_mac" for k in keys)


# --- names (Review Focus 5) ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rec,expected",
    [
        ({"nickName": "Den TV", "name": "LGwebOSTV", "vendor": "Vendor 1"}, ("Den TV", "nickname")),
        ({"name": "Vendor 2", "vendor": "Vendor 2"}, ("Vendor 2", "vendor")),
        ({"name": "laptop-1", "vendor": "Vendor 3"}, ("laptop-1", "dhcp")),
        ({}, ("AA:BB:CC:00:00:09", "mac")),
        # More of Review Focus 5: empty and whitespace fields fall through; name == vendor ignores case and padding.
        ({"nickName": "", "name": "", "vendor": ""}, ("AA:BB:CC:00:00:09", "mac")),
        ({"nickName": "  ", "name": None, "vendor": "Vendor 2 Inc."}, ("Vendor 2 Inc.", "vendor")),
        ({"name": "VENDOR 2 ", "vendor": "Vendor 2"}, ("Vendor 2", "vendor")),
        ({"name": "Vendor 2"}, ("Vendor 2", "dhcp")),
        ({"nickName": "Den TV"}, ("Den TV", "nickname")),
    ],
)
def test_name_and_source(rec, expected):
    assert name_and_source(rec, "AA:BB:CC:00:00:09") == expected


@pytest.mark.parametrize("set_name", SETS)
def test_fixture_names_cover_every_source(set_name):
    records = bundle(set_name).update_clients
    sources = {name_and_source(r, mac)[1] for mac, r in records.items()}
    assert sources == {"nickname", "dhcp", "vendor", "mac"}


# --- guest flag ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "rec,guest",
    [({"isGN": "2"}, True), ({"isGN": "1"}, True), ({"isGN": ""}, False), ({"isGN": "0"}, False), ({}, False)]
    + [({"isGN": None}, False), ({"isGN": " 3 "}, True)],
)
def test_is_guest_from_isgn(rec, guest):
    # ASSUMPTION AR-004: isGN names the guest network a client is on; empty means the main network.
    assert is_guest(rec) is guest


@pytest.mark.parametrize("set_name", SETS)
def test_guest_flag_follows_isgn_not_the_connection_suffix(set_name):
    b = bundle(set_name)
    wireless = [r for r in b.update_clients.values() if r.get("isWL") not in ("0", "", None)]
    guests = [r for r in wireless if is_guest(r)]
    # The library marks every wireless client a guest; here only the clients on the guest network are.
    assert guests and len(guests) < len(wireless)
    assert {r["sdn_type"] for r in wireless if not is_guest(r) and r.get("ssid")} == {"MAINFH"}


# --- backhaul --------------------------------------------------------------------------------------------------

ROUTER = "AA:BB:CC:00:00:01"
NODE = "AA:BB:CC:00:00:02"
NODE_B = "AA:BB:CC:00:00:03"


def test_ethernet_backhaul():
    # ASSUMPTION AR-001: re_path 16 with no wireless parent means ethernet backhaul.
    assert decode_backhaul(bundle("healthy").node("node")) == ("ethernet", "16")


@pytest.mark.parametrize(
    ("re_path", "expected"),
    [
        # ASSUMPTION AR-015: every value below is read from the library's source, not seen on a router.
        ("1", "ethernet"),
        ("16", "ethernet"),
        ("32", "ethernet"),
        ("64", "ethernet"),
        ("2", "2.4GHz"),
        ("4", "5GHz"),
        ("6", "5GHz"),
        ("8", "5GHz"),  # the second 5 GHz radio upstream on a tri-band device: not told apart here
        ("10", "5GHz"),
        ("128", "6GHz"),
        ("512", "mlo"),
        ("0", "unknown"),
        ("", "unknown"),
        ("3", "unknown"),
        ("7", "unknown"),
        ("256", "unknown"),
        ("1024", "unknown"),
        ("-1", "unknown"),
        ("abc", "unknown"),
    ],
)
def test_every_known_re_path_value_names_the_backhaul(re_path, expected):
    """With no parent field set, ``re_path`` alone decides."""
    assert decode_backhaul({"re_path": re_path}) == (expected, re_path)


def test_missing_or_none_re_path_is_unknown():
    assert decode_backhaul({}) == ("unknown", "")
    assert decode_backhaul({"re_path": None}) == ("unknown", "")


@pytest.mark.parametrize(
    "node,expected",
    [
        ({"re_path": "16", "pap2g": "", "pap5g": "", "pap6g": ""}, ("ethernet", "16")),
        # The parent field agrees with re_path.
        ({"re_path": "2", "pap2g": ROUTER}, ("2.4GHz", "2")),
        ({"re_path": "4", "pap5g": ROUTER}, ("5GHz", "4")),
        ({"re_path": "128", "pap6g": ROUTER}, ("6GHz", "128")),
        # The router contradicts itself (re_path names one band, the one parent field another, or a cable).
        ({"re_path": "2", "pap5g": ROUTER}, ("unknown", "2")),
        ({"re_path": "4", "pap6g": ROUTER}, ("unknown", "4")),
        ({"re_path": "128", "pap2g": ROUTER}, ("unknown", "128")),
        ({"re_path": "16", "pap5g": ROUTER}, ("unknown", "16")),
        ({"re_path": "4", "papmlo": ROUTER}, ("unknown", "4")),
        ({"re_path": "16", "papmlo": ROUTER}, ("unknown", "16")),
        # Several parents named: the band is not known, so it is not guessed.
        ({"re_path": "4", "pap5g": ROUTER, "pap6g": ROUTER}, ("unknown", "4")),
        ({"re_path": "", "pap5g": ROUTER, "pap6g": ROUTER}, ("unknown", "")),
        # An MLO backhaul is MLO whichever per-band parent fields the router also fills in.
        ({"re_path": "512", "papmlo": ROUTER}, ("mlo", "512")),
        ({"re_path": "512", "pap5g": ROUTER}, ("mlo", "512")),
    ],
)
def test_decode_backhaul_cross_checks_the_parent_fields(node, expected):
    assert decode_backhaul(node) == expected


@pytest.mark.parametrize(
    "node,expected",
    [
        # re_path is not a value we know and exactly one parent field is set: that band, as before.
        ({"re_path": "3", "pap5g": ROUTER}, ("5GHz", "3")),
        ({"re_path": "0", "pap2g": ROUTER}, ("2.4GHz", "0")),
        ({"re_path": "", "pap6g": ROUTER}, ("6GHz", "")),
        ({}, ("unknown", "")),
        ({"pap5g": ROUTER}, ("5GHz", "")),
        # An MLO parent alone with an unknown re_path is not enough to name anything.
        ({"re_path": "3", "papmlo": ROUTER}, ("unknown", "3")),
        ({"re_path": "0", "pap2g": "", "pap5g": ""}, ("unknown", "0")),
    ],
)
def test_unknown_re_path_falls_back_to_the_single_parent_field(node, expected):
    assert decode_backhaul(node) == expected


def test_stale_node_backhaul_is_unknown():
    assert decode_backhaul(bundle("stale_node").node("node")) == ("unknown", "0")


# --- backhaul details: signal, link rate, parent -----------------------------------------------------------------


def mesh_router(**fields):
    return {
        "mac": ROUTER,
        "ap2g": ROUTER,
        "ap5g": "AA:BB:CC:00:00:31",
        "ap6g": "AA:BB:CC:00:00:32",
        "wired_mac": [],
        **fields,
    }


def mesh_node(**fields):
    return {"mac": NODE, "re_path": "0", "wired_mac": [], **fields}


@pytest.mark.parametrize(
    ("backhaul", "fields", "rssi"),
    [
        ("2.4GHz", {"re_path": "2", "pap2g": ROUTER, "rssi2g": "-61"}, -61),
        ("5GHz", {"re_path": "4", "pap5g": "AA:BB:CC:00:00:31", "rssi5g": "-48"}, -48),
        ("6GHz", {"re_path": "128", "pap6g": "AA:BB:CC:00:00:32", "rssi6g": "-70"}, -70),
        # The signal of the band the backhaul is on, never another band's.
        ("5GHz", {"re_path": "4", "pap5g": "AA:BB:CC:00:00:31", "rssi5g": "-48", "rssi2g": "-30"}, -48),
        ("5GHz", {"re_path": "4", "rssi5g": " -48 "}, -48),
        ("5GHz", {"re_path": "4", "rssi5g": ""}, None),
        ("5GHz", {"re_path": "4"}, None),
        ("5GHz", {"re_path": "4", "rssi5g": None}, None),
        ("5GHz", {"re_path": "4", "rssi5g": "n/a"}, None),
        ("5GHz", {"re_path": "4", "rssi5g": "-48.5"}, None),
        ("5GHz", {"re_path": "4", "rssi5g": "-"}, None),
    ],
)
def test_backhaul_signal_is_the_rssi_of_the_backhaul_band(backhaul, fields, rssi):
    # ASSUMPTION AR-015: rssi{band} is the node's uplink signal in dBm.
    details = backhaul_details(mesh_node(**fields), [mesh_router(), mesh_node(**fields)], backhaul)
    assert details["rssi_dbm"] == rssi
    assert details["link_rate_mbps"] is None  # a wireless backhaul has no cable rate


@pytest.mark.parametrize(
    ("code", "rate"),
    [("t", 10), ("M", 100), ("G", 1000), ("Q", 2500), ("F", 5000), ("T", 10000), ("X", None), ("", None), ("Z", None)],
)
def test_wired_link_rate_from_the_letter_code(code, rate):
    # ASSUMPTION AR-015: the letter codes are the library's (t 10, M 100, G 1000, Q 2500, F 5000, T 10000, X down).
    node = mesh_node(re_path="16", wired_port={"wan_port_count": 1, "wan_port": {"WAN 0": {"link_rate": code}}})
    details = backhaul_details(node, [mesh_router(wired_mac=[NODE]), node], "ethernet")
    assert details["link_rate_mbps"] == rate
    assert details["rssi_dbm"] is None  # a cable has no signal


def test_wired_link_rate_is_none_when_the_ports_disagree_or_are_missing():
    two = {"wan_port": {"WAN 0": {"link_rate": "G"}, "WAN 1": {"link_rate": "Q"}}}
    one_down = {"wan_port": {"WAN 0": {"link_rate": "X"}, "WAN 1": {"link_rate": "Q"}}}
    for wired_port, expected in [
        (two, None),  # two ports up at different rates: which is the uplink is not known
        (one_down, 2500),
        ({}, None),
        (None, None),
        ({"wan_port": {}}, None),
        ({"wan_port": "G"}, None),
        ({"wan_port": {"WAN 0": "G"}}, None),
    ]:
        node = mesh_node(re_path="16", wired_port=wired_port)
        assert backhaul_details(node, [node], "ethernet")["link_rate_mbps"] == expected


def test_a_wireless_node_with_a_cable_port_reports_no_link_rate():
    node = mesh_node(re_path="4", wired_port={"wan_port": {"WAN 0": {"link_rate": "G"}}}, rssi5g="-50")
    assert backhaul_details(node, [node], "5GHz")["link_rate_mbps"] is None


def test_wireless_parent_is_the_node_whose_ap_equals_our_pap():
    node = mesh_node(re_path="4", pap5g="AA:BB:CC:00:00:31", rssi5g="-52")
    other = {"mac": NODE_B, "ap5g": "AA:BB:CC:00:00:41", "wired_mac": []}
    details = backhaul_details(node, [other, mesh_router(), node], "5GHz")
    assert details["parent_mac"] == ROUTER


def test_wireless_parent_match_ignores_case_and_padding_and_the_other_bands():
    node = mesh_node(re_path="2", pap2g=" aa:bb:cc:00:00:01 ")
    router = mesh_router(ap5g="AA:BB:CC:00:00:01")  # same MAC on another band does not count
    assert backhaul_details(node, [router, node], "2.4GHz")["parent_mac"] == ROUTER
    router = mesh_router(ap2g="", ap5g="AA:BB:CC:00:00:01")
    assert backhaul_details(node, [router, node], "2.4GHz")["parent_mac"] is None


def test_wireless_parent_is_a_daisy_chained_node_when_that_is_what_matches():
    parent = {"mac": NODE_B, "ap5g": "AA:BB:CC:00:00:41", "wired_mac": []}
    node = mesh_node(re_path="4", pap5g="AA:BB:CC:00:00:41")
    assert backhaul_details(node, [mesh_router(), parent, node], "5GHz")["parent_mac"] == NODE_B


@pytest.mark.parametrize(
    "others",
    [
        [],  # nothing else in the list
        [{"mac": ROUTER, "ap5g": "AA:BB:CC:00:00:99"}],  # nobody owns that BSSID
        [{"mac": ROUTER, "ap5g": "AA:BB:CC:00:00:31"}, {"mac": NODE_B, "ap5g": "AA:BB:CC:00:00:31"}],  # ambiguous
    ],
)
def test_wireless_parent_is_none_when_no_single_node_matches(others):
    node = mesh_node(re_path="4", pap5g="AA:BB:CC:00:00:31")
    assert backhaul_details(node, [*others, node], "5GHz")["parent_mac"] is None


def test_wireless_node_does_not_match_itself():
    node = mesh_node(re_path="4", pap5g="AA:BB:CC:00:00:31", ap5g="AA:BB:CC:00:00:31")
    assert backhaul_details(node, [node], "5GHz")["parent_mac"] is None


def test_wired_parent_is_the_node_whose_wired_mac_lists_us():
    node = mesh_node(re_path="16")
    router = mesh_router(wired_mac=[NODE.lower(), "AA:BB:CC:00:00:77"])
    assert backhaul_details(node, [router, node], "ethernet")["parent_mac"] == ROUTER
    # A chain: the first node lists the second, not the router.
    chained = {"mac": NODE_B, "re_path": "16", "wired_mac": []}
    first = mesh_node(re_path="16", wired_mac=[NODE_B])
    assert backhaul_details(chained, [mesh_router(wired_mac=[NODE]), first, chained], "ethernet")["parent_mac"] == NODE


def test_wired_parent_is_none_when_no_node_lists_us_or_two_do_or_the_list_is_odd():
    node = mesh_node(re_path="16")
    assert backhaul_details(node, [mesh_router(), node], "ethernet")["parent_mac"] is None
    both = [mesh_router(wired_mac=[NODE]), {"mac": NODE_B, "wired_mac": [NODE]}, node]
    assert backhaul_details(node, both, "ethernet")["parent_mac"] is None
    for odd in (None, "", NODE, {"x": NODE}, [None, 5]):
        assert backhaul_details(node, [mesh_router(wired_mac=odd), node], "ethernet")["parent_mac"] is None


def test_wired_node_does_not_list_itself_as_parent():
    node = mesh_node(re_path="16", wired_mac=[NODE])
    assert backhaul_details(node, [node], "ethernet")["parent_mac"] is None


@pytest.mark.parametrize("backhaul", ["unknown", "mlo"])
def test_unknown_and_mlo_backhauls_report_no_details(backhaul):
    # An MLO backhaul's signal and parent are not known from the one source this server reads: not guessed.
    node = mesh_node(
        re_path="512",
        papmlo=ROUTER,
        pap5g="AA:BB:CC:00:00:31",
        rssi5g="-50",
        rssi6g="-55",
        wired_port={"wan_port": {"WAN 0": {"link_rate": "G"}}},
    )
    nodes = [mesh_router(wired_mac=[NODE]), node]
    assert backhaul_details(node, nodes, backhaul) == {"rssi_dbm": None, "link_rate_mbps": None, "parent_mac": None}


def test_details_on_the_healthy_fixture_node():
    b = bundle("healthy")
    node = b.node("node")
    details = backhaul_details(node, b.onboarding["nodes"], "ethernet")
    assert details == {"rssi_dbm": None, "link_rate_mbps": 1000, "parent_mac": ROUTER}


def test_details_on_the_stale_fixture_node_are_all_none():
    b = bundle("stale_node")
    details = backhaul_details(b.node("node"), b.onboarding["nodes"], "unknown")
    assert details == {"rssi_dbm": None, "link_rate_mbps": None, "parent_mac": None}


# --- node state ------------------------------------------------------------------------------------------------


def test_stale_node_detected():
    # ASSUMPTION AR-002: offline per the router, yet its link is up and clients are attached under it.
    state, evidence = node_state(*bundle("stale_node").node_inputs("node"))
    assert state == "stale"
    assert evidence == ["port_link_up", "clients_attached", "port_labels_blank"]


def test_healthy_node_online():
    assert node_state(*bundle("healthy").node_inputs("node")) == ("online", [])


@pytest.mark.parametrize("set_name", SETS)
def test_router_online_in_both_sets(set_name):
    assert node_state(*bundle(set_name).node_inputs("router")) == ("online", [])


def test_powered_off_node_is_offline_not_stale():
    assert node_state({"online": "0"}, None, 0) == ("offline", [])
    assert node_state({"online": "0"}, {"L1": {"is_on": "0", "ui_display": ""}}, 0)[0] == "offline"


def test_blank_labels_alone_never_make_a_node_stale():
    assert node_state({"online": "0"}, {"L1": {"is_on": "0", "ui_display": ""}}, 0) == (
        "offline",
        ["port_labels_blank"],
    )


@pytest.mark.parametrize(
    "ports,clients,evidence",
    [
        ({"L1": {"is_on": "1", "ui_display": "LAN1"}}, 0, ["port_link_up"]),
        ({"L1": {"is_on": "0", "ui_display": "LAN1"}}, 3, ["clients_attached"]),
        (None, 1, ["clients_attached"]),
        ({}, 1, ["clients_attached"]),
    ],
)
def test_one_sign_of_life_is_enough(ports, clients, evidence):
    assert node_state({"online": "0"}, ports, clients) == ("stale", evidence)


def test_online_is_what_the_router_says():
    assert node_state({"online": "1"}, {"L1": {"is_on": "0", "ui_display": ""}}, 0) == ("online", [])
    assert node_state({"online": 1}, None, 0)[0] == "online"
    assert node_state({}, None, 0)[0] == "offline"
