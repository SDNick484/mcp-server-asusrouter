"""scripts/sanitise_capture.py on a small synthetic capture: consistent mapping, nothing original left, refusals.

Every "real" value below is invented for the test (locally administered MACs, a private range, a public DNS
resolver's well-known address); none comes from a capture.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent

ROUTER, NODE, PHONE, LAPTOP = "02:10:00:00:00:0A", "02:10:00:00:00:02", "02:10:00:00:00:33", "02:10:00:00:00:44"
TABLET, WATCH, TV = "02:10:00:00:00:55", "02:10:00:00:00:66", "02:10:00:00:00:77"


def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sanitise_capture", ROOT / "scripts" / "sanitise_capture.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["sanitise_capture"] = module
    spec.loader.exec_module(module)
    return module


sc = load_script()


def node(mac: str, alias: str, ip: str, online: str) -> dict[str, object]:
    return {
        "alias": alias,
        "model_name": "ZenWiFi_BD5",
        "fwver": "3.0.0.6.102_58395-g61d1716_553-g86403_Q7PA",
        "ip": ip,
        "mac": mac,
        "online": online,
        "re_path": "16",
        "ap2g_ssid_fh": "Synthetic Home",
        "config": {"misc": {"cfg_alias": alias}},
    }


def write_set(directory: Path, online: str, extra_hook: dict[str, str] | None = None) -> None:
    directory.mkdir(parents=True)
    nodes = [node(ROUTER, ROUTER.lower(), "10.20.0.1", "1"), node(NODE, "Upstairs Hall", "10.20.0.2", online)]
    allclients = {ROUTER: {"2G_1": {PHONE: {"ip": "10.20.0.33", "rssi": "-50"}}}, NODE: {"wired_mac": {LAPTOP: {}}}}
    (directory / "ajax_onboarding.asp__.txt").write_text(
        "﻿get_cfg_clientlist = " + json.dumps([nodes]) + ";\nget_allclientlist = " + json.dumps([allclients]) + ";"
    )
    records = {
        PHONE: {
            "mac": PHONE,
            "name": "Alexs-Phone",
            "nickName": "Phone of Alex",
            "vendor": "Acme Corp",
            "ip": "10.20.0.33",
        },
        LAPTOP: {"mac": LAPTOP, "name": "Acme Corp", "nickName": "", "vendor": "Acme Corp", "ssid": "Synthetic Home"},
        # The router's name field holds the vendor again, in another case: derive.py compares them case-insensitively.
        TABLET: {"mac": TABLET, "name": "ACME CORP", "nickName": "", "vendor": "Acme Corp"},
        WATCH: {"mac": WATCH, "name": "watch-1", "nickName": "", "vendor": "Globex"},
        # A short vendor: matched only as a whole value, so it cannot hit unrelated text.
        TV: {"mac": TV, "name": "LG", "nickName": "", "vendor": "LG"},
    }
    body = json.dumps(records)
    (directory / "update_clients.asp__.txt").write_text(
        f"originData = {{\nfromNetworkmapd : [{body}],\nnmpClient : [{{}}]\n}}\nnetworkmap_fullscan = '0';\n"
    )
    ports = {"port_info": {ROUTER.lower(): {"L1": {"is_on": "1", "ui_display": "LAN1"}}, NODE: {"L1": {"is_on": "1"}}}}
    (directory / "get_port_status.cgi__node_mac=all.txt").write_text(json.dumps(ports))
    (directory / "detect_firmware.asp__.txt").write_text(
        "webs_state_update = '1';\nwebs_state_flag = '0';\nwebs_state_info = '3006_102_58601-gbeaed27_514-g99923';\n"
    )
    (directory / "ajax_status.xml__.txt").write_text(
        '<?xml version="1.0" ?>\n<devicemap><wan>wan0_ipaddr=9.9.9.9</wan>'
        "<sys>uptimeStr=Wed, 02 Dec 2026</sys></devicemap>"
    )
    hook = {
        "productid": "BT8",
        "firmver": "3.0.0.6",
        "label_mac": ROUTER,
        "lan_hwaddr": ROUTER,
        "serial_no": "SN123456",
        "wl0_ssid": "Synthetic Home",
        "wl0_wpa_psk": "hunter2",
        "wl0_nband": "2",
        "wl0_hwaddr": "02:10:00:00:00:99",
        "wan0_gateway": "9.9.9.9",
        "ddns_hostname_x": "synthetic-home.asuscomm.com",
        "get_wan_unit": 0,
        **(extra_hook or {}),
    }
    (directory / "appGet.cgi__hook=nvram_get(productid).txt").write_text(json.dumps(hook))
    (directory / "appGet.cgi__hook=cpu_usage(appobj).txt").write_text(json.dumps({"cpu_usage": {"cpu1_total": "1"}}))


@pytest.fixture
def captures(tmp_path: Path) -> Path:
    write_set(tmp_path / "raw" / "healthy", "1")
    write_set(tmp_path / "raw" / "stale_node", "0")
    return tmp_path / "raw"


ORIGINALS = [
    ROUTER,
    NODE,
    PHONE,
    LAPTOP,
    "021000000033",
    "10.20.0.",
    "9.9.9.9",
    "Alexs-Phone",
    "Phone of Alex",
    "Acme Corp",
    "Globex",
    "Synthetic Home",
    "Upstairs Hall",
    "synthetic-home",
    "SN123456",
    "hunter2",
]


def test_writes_nine_files_per_set_with_nothing_original_left(captures: Path, tmp_path: Path):
    assert sc.main([str(captures), str(tmp_path / "out")]) == 0
    for set_name in ("healthy", "stale_node"):
        files = sorted(p.name for p in (tmp_path / "out" / set_name).iterdir())
        assert len(files) == 9
        for name in files:
            text = (tmp_path / "out" / set_name / name).read_text(encoding="utf-8").lower()
            assert not [o for o in ORIGINALS if o.lower() in text], name


def test_mapping_is_consistent_across_files_and_sets(captures: Path):
    result, _m, _stats = sc.sanitise(captures)
    for set_name in ("healthy", "stale_node"):
        files = result[set_name]
        assert '"mac": "AA:BB:CC:00:00:01"' in files["onboarding.txt"]  # the router first
        assert '"mac": "AA:BB:CC:00:00:02"' in files["onboarding.txt"]  # then the node
        assert '"aa:bb:cc:00:00:01"' in files["port_status.json"]  # the source's case is kept
        assert '"lan_hwaddr":"AA:BB:CC:00:00:01"' in files["hook_identity.json"]
        assert '"ip": "192.0.2.1"' in files["onboarding.txt"] and '"ip": "192.0.2.2"' in files["onboarding.txt"]
        assert "203.0.113.1" in files["devicemap.xml"] and '"wan0_gateway":"203.0.113.1"' in files["hook_wan.json"]
    assert result["healthy"]["update_clients.txt"] == result["stale_node"]["update_clients.txt"]


def test_names_ssids_labels_and_hostname_become_placeholders(captures: Path):
    files = sc.sanitise(captures)[0]["healthy"]
    clients = files["update_clients.txt"]
    assert '"nickName": "client-01"' in clients and '"name": "client-02"' in clients
    assert '"name": "Vendor 1"' in clients  # the vendor again, which is what the router does with no name
    assert '"ssid": "example-ssid-1"' in clients and '"wl0_ssid":"example-ssid-1"' in files["hook_wlan.json"]
    assert '"alias": "node-1"' in files["onboarding.txt"] and '"cfg_alias": "node-1"' in files["onboarding.txt"]
    assert '"ddns_hostname_x":"router.example.com"' in files["hook_wan.json"]
    assert '"firmver":"3.0.0.6"' in files["hook_identity.json"]  # a version, not an address


def test_vendors_become_numbered_placeholders_the_same_in_every_set(captures: Path):
    stale = captures / "stale_node" / "update_clients.asp__.txt"
    stale.write_text(
        stale.read_text().replace(
            '"vendor": "Globex"',
            '"vendor": "Globex"}, "02:10:00:00:00:88": {"mac": "02:10:00:00:00:88", "vendor": "Initech"',
            1,
        )
    )
    result, m, _stats = sc.sanitise(captures)
    healthy, stale_set = (result[s]["update_clients.txt"] for s in ("healthy", "stale_node"))
    for text in (healthy, stale_set):
        records = sc.parse_update_clients(text)
        assert records["AA:BB:CC:00:00:03"]["vendor"] == "Vendor 1"  # first seen by placeholder MAC: Acme Corp
        assert records["AA:BB:CC:00:00:06"]["vendor"] == "Vendor 2"  # Globex
        assert records["AA:BB:CC:00:00:07"]["vendor"] == "Vendor 3"  # LG
    assert sc.parse_update_clients(stale_set)["AA:BB:CC:00:00:08"]["vendor"] == "Vendor 4"  # only in stale_node
    assert len(m.vendors) == 4
    assert not [v for v in ("acme", "globex", "initech") if v in (healthy + stale_set).lower()]


def test_a_name_equal_to_the_vendor_in_any_case_gets_the_vendor_placeholder(captures: Path):
    from asusrouter_mcp.derive import name_and_source

    raw = sc.parse_update_clients((captures / "healthy" / "update_clients.asp__.txt").read_text())
    clean = sc.parse_update_clients(sc.sanitise(captures)[0]["healthy"]["update_clients.txt"])
    assert [name_and_source(raw[mac], mac)[1] for mac in (LAPTOP, TABLET, TV)] == ["vendor"] * 3
    for mac in ("AA:BB:CC:00:00:04", "AA:BB:CC:00:00:05", "AA:BB:CC:00:00:07"):  # LAPTOP, TABLET, TV
        record = clean[mac]
        assert record["name"] == record["vendor"] and record["vendor"].startswith("Vendor ")
        assert name_and_source(record, mac) == (record["vendor"], "vendor")
    assert clean["AA:BB:CC:00:00:03"]["name"] == "client-02"  # a real name is still a client-NN, not a vendor


def test_vendor_is_no_longer_free_text(captures: Path):
    # The sanitiser's reviewed-key list no longer includes vendor: text under it must be rewritten, never kept.
    assert "vendor" not in sc.TEXT_OK


def test_an_original_vendor_left_anywhere_refuses_and_writes_nothing(
    captures: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    # ui_display is a reviewed key, so only the leak check stands between this vendor and the fixture.
    path = captures / "healthy" / "get_port_status.cgi__node_mac=all.txt"
    path.write_text(path.read_text().replace('"ui_display": "LAN1"', '"ui_display": "Globex gadget"'))
    assert sc.main([str(captures), str(tmp_path / "out")]) == 1
    assert not (tmp_path / "out").exists()
    err = capsys.readouterr().err
    assert "vendor" in err and "healthy/port_status.json" in err and "Globex" not in err


def test_leaks_counts_a_vendor_whatever_the_case_and_a_short_one_only_as_a_whole_value(captures: Path):
    m = sc.sanitise(captures)[1]
    assert sc.leaks('{"vendor": "Vendor 1"}', m) == {}
    assert sc.leaks('{"a": "x ACME CORP y"}', m) == {"vendor": 1}  # a long vendor is found inside text
    assert sc.leaks('{"vendor": "LG"}', m) == {"vendor": 1}  # a short one as a whole value, any key
    assert sc.leaks('{"vendor": "lg"}', m) == {"vendor": 1}
    assert sc.leaks('{"a": "LGwebOSTV", "b": "lg-nowhere"}', m) == {}  # and not inside unrelated text


def test_hooks_keep_only_allowlisted_keys(captures: Path):
    files = sc.sanitise(captures)[0]["healthy"]
    keys = set()
    for name in ("hook_main.json", "hook_identity.json", "hook_wan.json", "hook_wlan.json"):
        keys |= set(json.loads(files[name]))
    assert "serial_no" not in keys and "wl0_wpa_psk" not in keys and "wl0_hwaddr" not in keys
    assert {"productid", "wl0_nband", "get_wan_unit", "cpu_usage"} <= keys


def test_text_under_an_unreviewed_key_refuses_and_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    write_set(tmp_path / "raw" / "healthy", "1")
    # A new field on a client record: the JSON fixtures keep every field, so its text must be reviewed first.
    path = tmp_path / "raw" / "healthy" / "update_clients.asp__.txt"
    path.write_text(
        path.read_text().replace('"vendor": "Acme Corp", "ip"', '"vendor": "Acme Corp", "owner": "Sam", "ip"')
    )
    assert sc.main([str(tmp_path / "raw"), str(tmp_path / "out")]) == 1
    assert not (tmp_path / "out").exists()
    err = capsys.readouterr().err
    assert "owner" in err and "Sam" not in err


def test_a_secret_shaped_key_with_a_value_refuses(tmp_path: Path):
    write_set(tmp_path / "raw" / "healthy", "1")
    path = tmp_path / "raw" / "healthy" / "get_port_status.cgi__node_mac=all.txt"
    path.write_text(path.read_text().replace('"is_on": "1"', '"is_on": "1", "http_passwd": "1234"', 1))
    with pytest.raises(sc.Refused):
        sc.sanitise(tmp_path / "raw")
