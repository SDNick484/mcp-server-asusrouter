"""derive.py: band labels, client names and their source, the guest flag, backhaul, and stale-node evidence."""

from __future__ import annotations

import pytest

from asusrouter_mcp.derive import (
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
        ({"nickName": "Den TV", "name": "LGwebOSTV", "vendor": "LG"}, ("Den TV", "nickname")),
        ({"name": "Espressif", "vendor": "Espressif"}, ("Espressif", "vendor")),
        ({"name": "laptop-1", "vendor": "Lenovo"}, ("laptop-1", "dhcp")),
        ({}, ("AA:BB:CC:00:00:09", "mac")),
        # More of Review Focus 5: empty and whitespace fields fall through; name == vendor ignores case and padding.
        ({"nickName": "", "name": "", "vendor": ""}, ("AA:BB:CC:00:00:09", "mac")),
        ({"nickName": "  ", "name": None, "vendor": "Espressif Inc."}, ("Espressif Inc.", "vendor")),
        ({"name": "ESPRESSIF ", "vendor": "Espressif"}, ("Espressif", "vendor")),
        ({"name": "Espressif"}, ("Espressif", "dhcp")),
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


def test_ethernet_backhaul():
    # ASSUMPTION AR-001: re_path 16 with no wireless parent means ethernet backhaul.
    assert decode_backhaul(bundle("healthy").node("node")) == ("ethernet", "16")


@pytest.mark.parametrize(
    "node,expected",
    [
        ({"re_path": "16", "pap2g": "", "pap5g": "", "pap6g": ""}, ("ethernet", "16")),
        ({"re_path": "16", "pap5g": "AA:BB:CC:00:00:01"}, ("5GHz", "16")),
        ({"re_path": "2", "pap2g": "AA:BB:CC:00:00:01"}, ("2.4GHz", "2")),
        ({"re_path": "4", "pap6g": "AA:BB:CC:00:00:01"}, ("6GHz", "4")),
        ({"re_path": "0", "pap2g": "", "pap5g": ""}, ("unknown", "0")),
        ({"re_path": "64"}, ("unknown", "64")),
        ({}, ("unknown", "")),
        # Two parents named, or an MLO parent: the band is not known, so it is not guessed.
        ({"re_path": "4", "pap5g": "AA:BB:CC:00:00:01", "pap6g": "AA:BB:CC:00:00:01"}, ("unknown", "4")),
        ({"re_path": "16", "papmlo": "AA:BB:CC:00:00:01"}, ("unknown", "16")),
    ],
)
def test_decode_backhaul(node, expected):
    assert decode_backhaul(node) == expected


def test_stale_node_backhaul_is_unknown():
    assert decode_backhaul(bundle("stale_node").node("node")) == ("unknown", "0")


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
