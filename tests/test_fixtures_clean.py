"""The fixture lint: every committed fixture carries placeholders only.

The fixtures are derived from captures of a real home network (``scripts/sanitise_capture.py``), ``hook_fallback``
through ``healthy``, and the repo is public. This checks their structure, not a list of real values (which must never be
written down here):

- every MAC is ``AA:BB:CC:00:00:xx`` (either case, with colons or dashes),
- every IPv4 address is in a documentation range (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24), or is
  ``0.0.0.0``, loopback, or a ``255.x`` mask; the identity hook's ``firmver`` is a dotted version, not an address,
- every IPv6 address is in 2001:db8::/32,
- no key the deny rule matches carries a value,
- names, SSIDs, node aliases, and the DDNS hostname are the sanitiser's placeholders,
- every client vendor is ``Vendor N`` (or empty), and so is any client name that is not ``client-NN``: the vendor
  strings of a household's devices sketch its device inventory, so none may reach the repo.
"""

from __future__ import annotations

import ipaddress
import json
import re
from pathlib import Path

import pytest

from asusrouter_mcp.allowlist import SECRET_KEY
from tests.fixtureset import (
    ALL_SETS,
    FILES,
    FIXTURES,
    HOOK_CLIENTS,
    HOOK_FALLBACK,
    all_fixture_files,
    bundle,
    files_of,
    read_fixture,
)

MAC_RE = re.compile(r"(?<![0-9A-Fa-f:])((?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2})(?![0-9A-Fa-f:])")
# Not part of a longer dotted run: firmware versions such as 3.0.0.6.102 are not addresses.
IPV4_RE = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?!\.?\d)")
IPV6_RE = re.compile(r"(?<![0-9A-Fa-f:])([0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7})(?![0-9A-Fa-f:])")
FIRMVER = re.compile(r'"firmver"\s*:\s*"\d+(?:\.\d+){3}"')
JSON_STRING_PAIR = re.compile(r'"((?:[^"\\]|\\.)*)"\s*:\s*"((?:[^"\\]|\\.)*)"')
JSON_PAIR = re.compile(r'"((?:[^"\\]|\\.)*)"\s*:\s*("(?:[^"\\]|\\.)*"|null|true|false|-?\d[\d.eE+-]*|[\[{])')
VENDOR_PLACEHOLDER = re.compile(r"Vendor \d+")
CLIENT_PLACEHOLDER = re.compile(r"client-\d{2}")
VENDOR_KEYS = ("vendor", "name", "nickName")
DOC_NETWORKS = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]


def in_doc_ranges(ip: str) -> bool:
    if ip == "0.0.0.0" or ip.startswith(("127.", "255.")):
        return True
    try:
        address = ipaddress.IPv4Address(ip)
    except ValueError:
        return True  # 999.1.2.3 is not an address at all
    return any(address in net for net in DOC_NETWORKS)


def ipv6_outside_doc_range(text: str) -> list[str]:
    bad = []
    for candidate in IPV6_RE.findall(text):
        if not re.search(r"[0-9A-Fa-f]", candidate) or ("::" not in candidate and candidate.count(":") != 7):
            continue
        try:
            address = ipaddress.IPv6Address(candidate)
        except ValueError:
            continue
        if address not in ipaddress.ip_network("2001:db8::/32"):
            bad.append(candidate)
    return bad


def secret_shaped_keys(text: str) -> list[str]:
    """Keys the deny rule matches that carry anything but an empty string or null."""
    return [key for key, value in JSON_PAIR.findall(text) if SECRET_KEY.search(key) and value not in ('""', "null")]


def non_placeholder_vendor_values(text: str) -> list[str]:
    """Counts only: the keys (never the values) of ``vendor``, ``name``, and ``nickName`` strings that are neither
    empty, a ``Vendor N`` placeholder, nor (for a name) ``client-NN``."""
    bad = []
    for key, value in JSON_STRING_PAIR.findall(text):
        if key not in VENDOR_KEYS or value == "":
            continue
        if VENDOR_PLACEHOLDER.fullmatch(value) or (key != "vendor" and CLIENT_PLACEHOLDER.fullmatch(value)):
            continue
        bad.append(key)
    return bad


def test_every_set_has_every_file():
    for set_name in ALL_SETS:
        assert sorted(p.name for p in (FIXTURES / set_name).iterdir()) == sorted(files_of(set_name))
    assert sorted(p.name for p in FIXTURES.iterdir()) == sorted(ALL_SETS)


def test_the_hook_fallback_set_is_the_healthy_one_with_the_clients_moved_to_the_hook():
    """It is synthetic, so it may say nothing the capture does not: every other file is the same, the page is a stub,
    and the hook's object is the healthy page's record map. Regenerating ``healthy`` means rebuilding this set."""
    for name in set(FILES) - {"update_clients.txt"}:
        assert read_fixture(HOOK_FALLBACK, name) == read_fixture("healthy", name), name
    page = read_fixture("healthy", "update_clients.txt")
    record_map = page.split("fromNetworkmapd : [", 1)[1].split("],\nnmpClient", 1)[0]
    assert json.loads(read_fixture(HOOK_FALLBACK, HOOK_CLIENTS)) == {"get_clientlist": json.loads(record_map)}
    stub = read_fixture(HOOK_FALLBACK, "update_clients.txt")
    assert "Synthetic" in stub and not MAC_RE.search(stub)


@pytest.mark.parametrize("path", all_fixture_files(), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_fixture_clean(path: Path):
    text = path.read_text(encoding="utf-8")
    assert not [m for m in MAC_RE.findall(text) if not m.upper().replace("-", ":").startswith("AA:BB:CC:00:00:")]
    assert not [ip for ip in IPV4_RE.findall(FIRMVER.sub("", text)) if not in_doc_ranges(ip)]
    assert not ipv6_outside_doc_range(text)
    assert not secret_shaped_keys(text)
    assert not non_placeholder_vendor_values(text)


def test_the_lint_catches_what_it_should():
    assert MAC_RE.findall('"mac": "00:11:22:33:44:55"') and not in_doc_ranges("10.1.2.3")
    assert not in_doc_ranges("198.18.0.1") and in_doc_ranges("203.0.113.9") and in_doc_ranges("255.255.254.0")
    assert IPV4_RE.findall("fwver 3.0.0.6.102_58601") == []
    assert ipv6_outside_doc_range("fe80::1 2001:db8::5") == ["fe80::1"]
    assert ipv6_outside_doc_range('"wlConnectTime": "10:23:27"') == []
    assert secret_shaped_keys('{"wl0_wpa_psk":"hunter2","wl0_ssid":"x"}') == ["wl0_wpa_psk"]
    assert secret_shaped_keys('{"serial_no": "", "token": null}') == []
    assert non_placeholder_vendor_values('{"vendor": "Acme Corp", "name": "Acme Corp", "nickName": "Den TV"}') == [
        "vendor",
        "name",
        "nickName",
    ]
    assert non_placeholder_vendor_values('{"vendor": "Vendor 12", "name": "client-03", "nickName": ""}') == []
    assert non_placeholder_vendor_values('{"vendor": "client-03", "name": "vendor 1", "model_name": "BT8"}') == [
        "vendor",
        "name",
    ]


@pytest.mark.parametrize("set_name", ALL_SETS)
def test_client_names_and_vendors_are_placeholders(set_name):
    records = bundle(set_name).update_clients
    assert any(r.get("vendor") for r in records.values())  # the check below is not vacuous
    for record in records.values():
        vendor = record.get("vendor") or ""
        assert vendor == "" or VENDOR_PLACEHOLDER.fullmatch(vendor)
        for key in ("name", "nickName"):
            value = record.get(key) or ""
            assert value == "" or CLIENT_PLACEHOLDER.fullmatch(value) or VENDOR_PLACEHOLDER.fullmatch(value), key


@pytest.mark.parametrize("set_name", ALL_SETS)
def test_ssids_labels_and_hostnames_are_placeholders(set_name):
    b = bundle(set_name)
    ssids = [v for k, v in b.hook_wlan.items() if k.endswith("_ssid") and v]
    ssids += [r["ssid"] for r in b.update_clients.values() if r.get("ssid")]
    for node in b.onboarding["nodes"]:
        ssids += [v for k, v in node.items() if k.endswith(("_ssid", "_ssid_fh")) and v]
        assert MAC_RE.fullmatch(node["alias"]) or re.fullmatch(r"node-\d+", node["alias"])
    assert ssids and all(re.fullmatch(r"example-ssid-\d+", s) for s in ssids)
    assert b.hook_wan["ddns_hostname_x"] in ("", "router.example.com")


@pytest.mark.parametrize("set_name", ALL_SETS)
def test_hook_fixtures_hold_only_allowlisted_keys(set_name):
    from asusrouter_mcp.allowlist import READ_HOOKS, READ_NVRAM_KEYS

    for name in (n for n in files_of(set_name) if n.startswith("hook_")):
        keys = set(json.loads((FIXTURES / set_name / name).read_text(encoding="utf-8")))
        assert keys <= READ_NVRAM_KEYS | READ_HOOKS, name
