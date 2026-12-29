"""parse.py: the readers over both fixture sets, the deny rule, and failures without bodies."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import pytest

from asusrouter_mcp.allowlist import SECRET_KEY
from asusrouter_mcp.errors import ParseFailed
from asusrouter_mcp.parse import (
    ClientListStub,
    parse_clientlist_hook,
    parse_devicemap,
    parse_firmware,
    parse_hook,
    parse_onboarding,
    parse_port_status,
    parse_update_clients,
    strip_secrets,
)
from tests.fixtureset import HOOK_CLIENTS, HOOK_FALLBACK, SETS, bundle, read_fixture

MAC = re.compile(r"^([0-9A-F]{2}:){5}[0-9A-F]{2}$")


def healthy(name: str) -> str:
    return read_fixture("healthy", name)


# --- onboarding ------------------------------------------------------------------------------------------------


def test_onboarding_nodes_and_attachment():
    o = parse_onboarding(healthy("onboarding.txt"))
    assert len(o["nodes"]) == 2 and set(o["attached"]) <= {n["mac"].upper() for n in o["nodes"]}


@pytest.mark.parametrize("set_name", SETS)
def test_onboarding_shapes(set_name):
    o = bundle(set_name).onboarding
    assert set(o) == {"nodes", "attached", "wired", "wireless"}
    for node_mac, connections in o["attached"].items():
        assert MAC.match(node_mac)
        for key, clients in connections.items():
            assert isinstance(key, str) and clients, key
            assert all(MAC.match(c) for c in clients)
    for node_mac, clients in o["wired"].items():
        assert MAC.match(node_mac) and all(MAC.match(c) for c in clients)
    for node_mac, connections in o["wireless"].items():
        assert MAC.match(node_mac)
        assert all(MAC.match(c) for clients in connections.values() for c in clients)


@pytest.mark.parametrize("set_name", SETS)
def test_client_lists_are_keyed_by_known_nodes(set_name):
    # get_wiredclientlist and get_allclientlist's wired_mac are separate snapshots and differ by a few clients in
    # both captures (the healthy one lists the AiMesh node as a wired client of the router), so only the keys
    # are held to the node list.
    o = bundle(set_name).onboarding
    nodes = {n["mac"].upper() for n in o["nodes"]}
    assert set(o["attached"]) <= nodes and set(o["wired"]) <= nodes and set(o["wireless"]) <= nodes


def test_onboarding_without_the_node_list_fails():
    with pytest.raises(ParseFailed) as e:
        parse_onboarding("cfg_note = '3';")
    assert e.value.detail == {"endpoint": "ajax_onboarding.asp"}


# --- update_clients --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("set_name", SETS)
def test_update_clients_keyed_by_uppercase_mac_only(set_name):
    records = bundle(set_name).update_clients
    assert len(records) > 50
    assert all(MAC.match(mac) for mac in records)
    assert all(isinstance(r, dict) and r["mac"].upper() == mac for mac, r in records.items())


def test_update_clients_drops_non_mac_keys():
    text = (
        'originData = {fromNetworkmapd : [{"aa:bb:cc:00:00:09": {"mac": "aa:bb:cc:00:00:09", "name": "x"},'
        ' "maclist": ["aa:bb:cc:00:00:09"], "ClientAPILevel": "2"}], nmpClient : [{}]}\nnetworkmap_fullscan = 0;'
    )
    assert parse_update_clients(text) == {"AA:BB:CC:00:00:09": {"mac": "aa:bb:cc:00:00:09", "name": "x"}}


@pytest.mark.parametrize(
    "text",
    [
        "<script>httpApi.hookGet('get_clientlist')</script>",
        "originData = {customList: [], staticList: ''}\nnetworkmap_fullscan = 0;",  # pre-fromNetworkmapd firmware
    ],
)
def test_update_clients_other_page_shapes_fail(text):
    with pytest.raises(ParseFailed) as e:
        parse_update_clients(text)
    assert e.value.detail == {"endpoint": "update_clients.asp"}


def test_update_clients_without_records_fails():
    with pytest.raises(ParseFailed) as e:
        parse_update_clients("<html>login</html>")
    assert e.value.detail == {"endpoint": "update_clients.asp"}


# --- the client page without data, and the hook that has it (ASSUMPTION AR-016) ------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        read_fixture(HOOK_FALLBACK, "update_clients.txt"),
        "<script>httpApi.hookGet('get_clientlist')</script>",
        "originDataTmp = originData;\nhttpApi.hookGet('get_clientlist');",
    ],
)
def test_the_client_page_stub_is_told_apart(text):
    with pytest.raises(ClientListStub) as e:
        parse_update_clients(text)
    # Anywhere the fallback does not reach, it is an ordinary parse failure of the page.
    assert isinstance(e.value, ParseFailed) and e.value.code == "parse_failed"
    assert e.value.detail == {"endpoint": "update_clients.asp"} and "hookGet" not in str(e.value)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "<html>login</html>",
        "get_clientlist",
        "originData = {customList: [], staticList: ''}\nnetworkmap_fullscan = 0;",
        # A data page that cannot be read is broken, not a stub, even with the marker somewhere in it.
        'originData = {fromNetworkmapd : [{"aa:bb:cc:00:00:09": {"name": "httpApi.hookGet"',
        'originData = {fromNetworkmapd : [{"a": httpApi.hookGet}]}\nnetworkmap_fullscan = 0;',
        "originData={}\nhttpApi.hookGet('get_clientlist');",
    ],
)
def test_a_broken_client_page_is_not_a_stub(text):
    with pytest.raises(ParseFailed) as e:
        parse_update_clients(text)
    assert type(e.value) is ParseFailed and e.value.detail == {"endpoint": "update_clients.asp"}


def test_a_client_named_like_the_marker_does_not_make_a_data_page_a_stub():
    record = '{"mac": "aa:bb:cc:00:00:09", "name": "httpApi.hookGet"}'
    text = f'originData = {{fromNetworkmapd : [{{"aa:bb:cc:00:00:09": {record}}}]}}\nnetworkmap_fullscan = 0;'
    assert parse_update_clients(text) == {"AA:BB:CC:00:00:09": json.loads(record)}


def test_the_hook_gives_what_the_page_gives_on_the_same_records():
    records = parse_clientlist_hook(read_fixture(HOOK_FALLBACK, HOOK_CLIENTS))
    assert records == parse_update_clients(healthy("update_clients.txt")) and len(records) > 50


def test_the_hook_reader_keeps_mac_records_only_uppercases_them_and_drops_secrets():
    text = (
        '{"get_clientlist": {"aa:bb:cc:00:00:09": {"mac": "aa:bb:cc:00:00:09", "name": "x", "wpa_psk": "hunter2"},'
        ' "AA:BB:CC:00:00:0A": "not a record", "maclist": ["aa:bb:cc:00:00:09"], "ClientAPILevel": "7"}}'
    )
    assert parse_clientlist_hook(text) == {"AA:BB:CC:00:00:09": {"mac": "aa:bb:cc:00:00:09", "name": "x"}}


@pytest.mark.parametrize(
    "text",
    [
        "",
        "{}",
        '{"cpu_usage": {}}',
        '{"get_clientlist": ""}',
        '{"get_clientlist": ["AA:BB:CC:00:00:09"]}',
        '{"get_clientlist": }',
        "<html>secret-ish</html>",
    ],
)
def test_a_hook_answer_without_the_client_list_fails(text):
    with pytest.raises(ParseFailed) as e:
        parse_clientlist_hook(text)
    assert type(e.value) is ParseFailed and e.value.detail == {"endpoint": "appGet.cgi"}
    assert "secret-ish" not in str(e.value)


# --- port status -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("set_name", SETS)
def test_port_status_per_node(set_name):
    b = bundle(set_name)
    assert set(b.port_status) == {n["mac"].upper() for n in b.onboarding["nodes"]}
    for ports in b.port_status.values():
        assert ports and all("is_on" in fields and "ui_display" in fields for fields in ports.values())


def test_parse_failure_has_no_body():
    with pytest.raises(ParseFailed) as e:
        parse_port_status("<html>secret-ish</html>")
    assert "secret-ish" not in str(e.value)
    assert e.value.detail == {"endpoint": "get_port_status.cgi"}


def test_a_failed_read_logs_no_body(caplog):
    # The library's JSON reader logs the whole response at ERROR when it cannot decode it. parse.py keeps the
    # library's loggers quiet, so a body never reaches a log line.
    caplog.set_level(logging.DEBUG)
    with pytest.raises(ParseFailed):
        parse_port_status('{"port_info": secret-ish')
    with pytest.raises(ParseFailed):
        parse_hook('{"wl0_ssid": secret-ish')
    assert "secret-ish" not in caplog.text


# --- firmware, devicemap, hooks --------------------------------------------------------------------------------


@pytest.mark.parametrize("set_name", SETS)
def test_firmware_state(set_name):
    fw = bundle(set_name).firmware
    assert {"webs_state_update", "webs_state_flag", "webs_state_info"} <= set(fw)


def test_firmware_garbage_fails():
    with pytest.raises(ParseFailed) as e:
        parse_firmware("<html>nope</html>")
    assert e.value.detail == {"endpoint": "detect_firmware.asp"}


@pytest.mark.parametrize("set_name", SETS)
def test_devicemap_groups(set_name):
    dm = bundle(set_name).devicemap
    assert {"wan", "wan0", "sys"} <= set(dm)
    assert "uptimeStr" in dm["sys"]


def test_devicemap_garbage_fails():
    with pytest.raises(ParseFailed) as e:
        parse_devicemap("not xml at all")
    assert e.value.detail == {"endpoint": "ajax_status.xml"}


@pytest.mark.parametrize(
    "text",
    [
        "<devicemap></devicemap>",
        "<devicemap>words</devicemap>",
        "<other><wan>1</wan></other>",
        # An entity declaration is refused, not expanded.
        '<!DOCTYPE d [<!ENTITY a "x">]><devicemap><sys>uptimeStr=&a;</sys></devicemap>',
    ],
)
def test_devicemap_other_documents_fail(text):
    with pytest.raises(ParseFailed) as e:
        parse_devicemap(text)
    assert e.value.detail == {"endpoint": "ajax_status.xml"}


def test_devicemap_groups_are_always_there_and_single_elements_are_whole():
    dm = parse_devicemap("<devicemap><usb>modem_enable=1</usb><first_wan>2</first_wan></devicemap>")
    assert set(dm) == {"wan", "wan0", "wan1", "usb", "vpn", "sys", "qtn", "sim", "dhcp", "diag"}
    assert dm["wan0"] == {"status": "2"}
    # An element that occurs once is one value, not a string to index by character.
    assert dm["usb"] == {"status": "modem_enable=1", "modem_enable": "1"}


@pytest.mark.parametrize("set_name", SETS)
def test_hooks(set_name):
    b = bundle(set_name)
    assert {"cpu_usage", "memory_usage", "netdev"} <= set(b.hook_main)
    assert b.hook_identity["productid"] == "BT8"
    assert "get_wan_unit" in b.hook_wan
    assert b.hook_wlan["wl2_nband"] == "4"


def test_hook_empty_object_is_empty_not_a_failure():
    assert parse_hook("{\n\n}\n") == {}


def test_hook_garbage_fails():
    with pytest.raises(ParseFailed) as e:
        parse_hook("<html>login</html>")
    assert e.value.detail == {"endpoint": "appGet.cgi"}


# --- parity with the asusrouter 1.21 readers ---------------------------------------------------------------------

# The golden files are the complete output of these two parsers as the asusrouter 1.21.4 readers produced it from the
# sanitised fixtures. asusrouter 2.x dropped both readers, so parse.py owns them and must give the same answer.
GOLDEN = Path(__file__).parent / "golden"


@pytest.mark.parametrize("set_name", SETS)
@pytest.mark.parametrize(
    "name,parse,fixture",
    [
        ("devicemap", parse_devicemap, "devicemap.xml"),
        ("update_clients", parse_update_clients, "update_clients.txt"),
    ],
)
def test_parity_with_the_1_21_readers(set_name, name, parse, fixture):
    golden = json.loads((GOLDEN / f"{name}.{set_name}.json").read_text(encoding="utf-8"))
    assert parse(read_fixture(set_name, fixture)) == golden


# --- the deny rule ---------------------------------------------------------------------------------------------


def test_strip_secrets_nested():
    assert strip_secrets({"a": {"wl0_wpa_psk": "x", "ok": 1}}) == {"a": {"ok": 1}}


def test_strip_secrets_in_lists_and_leaves_input_alone():
    original = {"l": [{"http_passwd": "x", "n": 1}, "s"], "serial_no": "x", "token": {"deep": 1}}
    assert strip_secrets(original) == {"l": [{"n": 1}, "s"]}
    assert original["serial_no"] == "x"


@pytest.mark.parametrize(
    "parse,text",
    [
        (parse_hook, '{"wl0_ssid": "example-ssid-1", "wl0_wpa_psk": "hunter2", "wl0_radius_key": "x"}'),
        (parse_port_status, '{"port_info": {"AA:BB:CC:00:00:01": {"L1": {"is_on": "1", "http_passwd": "x"}}}}'),
    ],
)
def test_parsers_drop_secrets(parse, text):
    out = json.dumps(parse(text))
    assert "hunter2" not in out and not [k for k in re.findall(r'"([^"]+)":', out) if SECRET_KEY.search(k)]


def test_onboarding_drops_secrets():
    text = 'get_cfg_clientlist = [[{"mac": "AA:BB:CC:00:00:01", "online": "1", "pap2g_psk": "x"}]];'
    o = parse_onboarding(text)
    assert o["nodes"] == [{"mac": "AA:BB:CC:00:00:01", "online": "1"}]
    assert o["attached"] == {} and o["wired"] == {} and o["wireless"] == {}


@pytest.mark.parametrize("set_name", SETS)
def test_router_firmware_sources_agree(set_name):
    # ASSUMPTION AR-007: the router's own newfwver and detect_firmware.asp's flag agree (here: no update in both).
    b = bundle(set_name)
    assert b.node("router")["newfwver"] == "" and b.firmware["webs_state_flag"] == "0"


def test_node_newfwver_only_while_online():
    # The stuck node stops reporting an available update; the healthy capture shows one.
    assert bundle("healthy").node("node")["newfwver"] and not bundle("stale_node").node("node")["newfwver"]
