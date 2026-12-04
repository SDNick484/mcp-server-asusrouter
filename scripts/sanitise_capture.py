"""Turn raw router captures into the sanitised fixture sets the tests and ``sim`` mode serve.

Usage: python scripts/sanitise_capture.py SRC DST

  SRC  a directory holding one directory per capture set (for example ``healthy/`` and ``stale_node/``), each with
       the raw response bodies a capture run saved, named after the endpoint and query string
       (``ajax_onboarding.asp__.txt``, ``appGet.cgi__hook=...txt``). Raw captures stay outside the repo.
  DST  the fixtures directory (``src/asusrouter_mcp/sim/fixtures``); ``DST/<set>/`` gets the nine fixture files.

All sets are read before anything is written, so one real value maps to the same placeholder in every file of
every set and joins between endpoints still work:

- MACs become ``AA:BB:CC:00:00:NN`` (the router first, then the AiMesh nodes, then every other MAC in sorted
  order), keeping the source's letter case. A known MAC written without separators is replaced too.
- IPv4: private and other non-global addresses become ``192.0.2.N`` (router first, then nodes), global ones
  (WAN address, gateway, DNS) ``203.0.113.N``; ``0.0.0.0``, ``127.x``, and ``255.x`` masks stay. IPv6 becomes
  ``2001:db8::N``.
- Client names and nicknames become ``client-NN``, except a value that is a vendor string (the router fills
  ``name`` with the vendor when it has nothing better): that takes the vendor's placeholder, so the "name equals
  the vendor" rule in ``derive.py`` still holds. Vendors become ``Vendor N``, one per distinct vendor across all
  sets, numbered in the order first seen in the records sorted by placeholder MAC. A vendor string, or a name that
  differs from one only in case, maps to the same placeholder. The vendors of a household's devices sketch its
  device inventory, so none stays.
- SSIDs become ``example-ssid-N``, AiMesh node aliases ``node-N``, the DDNS hostname ``router.example.com``.
- Hook fixtures keep only the hook functions and nvram keys on the read allowlist (``allowlist.py``), so serials,
  hardware addresses, and every key the deny rule matches are dropped there.
- Any other string value that contains a letter must sit under a key reviewed below (model names, firmware
  versions, enums, port labels); an unreviewed one stops the run, naming the key, so a new field is looked at
  before it can reach a fixture.

Before writing, every fixture is checked: no original MAC, address, name, SSID, alias, or hostname left in it (case
insensitive, MACs also without separators), no secret-shaped key with a value, every MAC and IPv4 a placeholder,
and every file still parses (``parse.py``) to the same number of nodes, clients, and ports. A failed check writes
nothing. Output is counts only, never a value.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import re
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from asusrouter_mcp.allowlist import READ_NVRAM_KEYS, SECRET_KEY
from asusrouter_mcp.parse import (
    parse_devicemap,
    parse_firmware,
    parse_hook,
    parse_onboarding,
    parse_port_status,
    parse_update_clients,
)

# fixture file -> raw capture file
TEXT_SOURCES = {
    "onboarding.txt": "ajax_onboarding.asp__.txt",
    "update_clients.txt": "update_clients.asp__.txt",
    "port_status.json": "get_port_status.cgi__node_mac=all.txt",
    "firmware.txt": "detect_firmware.asp__.txt",
    "devicemap.xml": "ajax_status.xml__.txt",
}
HOOK_GLOB = "appGet.cgi__hook=*.txt"
MAIN_HOOKS = ("cpu_usage", "memory_usage", "netdev")
IDENTITY_KEYS = ("productid", "firmver", "buildno", "extendno", "label_mac", "lan_hwaddr", "odmpid")

MAC_COLON = re.compile(r"(?<![0-9A-Fa-f:])((?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2})(?![0-9A-Fa-f:])")
MAC_FULL = re.compile(r"^(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}$")
HEX12 = re.compile(r"(?<![0-9A-Fa-f])([0-9A-Fa-f]{12})(?![0-9A-Fa-f])")
# Not part of a longer dotted run: firmware versions such as 3.0.0.6.102 are not addresses.
IPV4 = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?!\.?\d)")
IPV6_CANDIDATE = re.compile(r"(?<![0-9A-Fa-f:])([0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7})(?![0-9A-Fa-f:])")
JSON_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"(\s*:)?')
SINGLE_QUOTED = re.compile(r"'([^'\\]*)'")
XML_TEXT = re.compile(r"<(\w+)>([^<]*)</\1>")
FIRMWARE_VERSION = re.compile(r"^\d{4}_\d+_\d+-g[0-9a-f]+_\d+-g[0-9a-f]+$")
DOTTED_VERSION = re.compile(r"^\d+(?:\.\d+){3}$")
FIRMVER = re.compile(r'"firmver"\s*:\s*"\d+(?:\.\d+){3}"')
LETTER = re.compile(r"[A-Za-z]")
DOC_NETWORKS = ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")

NAME_KEYS = frozenset({"name", "nickName"})
VENDOR_KEY = "vendor"
LABEL_KEYS = frozenset({"alias", "cfg_alias"})
HOSTNAME_KEYS = frozenset({"ddns_hostname_x"})
HOSTNAME_PLACEHOLDER = "router.example.com"

# Keys whose values may keep letters as they are: model names, firmware versions, enums, port labels, interface
# names. Vendor strings are not here: they are rewritten. Reviewed against both capture sets; anything else with a
# letter stops the run.
TEXT_OK = frozenset(
    {
        # ajax_onboarding.asp
        "model_name",
        "ui_model_name",
        "icon_model_name",
        "product_id",
        "frs_model_name",
        "fwver",
        "newfwver",
        "tcode",
        "prefix",
        "label_name",
        "link_rate",  # wired_port of a node: a one-letter rate code
        # update_clients.asp
        "from",
        "internetMode",
        "ipMethod",
        "sdn_type",
        "wlAuth",
        # get_port_status.cgi
        "ui_display",
        "ifname",
        # appGet.cgi
        "wans_mode",
        "wans_dualwan",
        "wan0_proto",
        "wan1_proto",
        "productid",
        "extendno",
        "odmpid",
        "wl_ifnames",
    }
)
TEXT_OK_RADIO_SUFFIXES = frozenset({"auth_mode_x", "crypto", "lanaccess", "chanspec"})
RADIO_KEY = re.compile(r"^wl\d(?:\.\d)?_(\w+)$")
DEVICEMAP_TEXT_OK = frozenset({"uptimeStr", "vpnc_proto"})
# What the placeholders themselves look like, so a scrubbed value is not mistaken for an unreviewed one.
PLACEHOLDER_PART = re.compile(
    r"^(?:AA:BB:CC:00:00:[0-9A-F]{2}|aa:bb:cc:00:00:[0-9a-f]{2}|2001:db8::[0-9a-f]+|0x[0-9a-fA-F]+)$"
)


class Refused(Exception):
    """A check failed; nothing is written. The message names files, keys, and counts, never values."""


def canonical_mac(mac: str) -> str:
    return mac.replace("-", ":").upper()


def is_ssid_key(key: str) -> bool:
    return key == "ssid" or key.endswith(("_ssid", "_ssid_fh"))


def keep_ipv4(ip: str) -> bool:
    """Addresses that identify nothing, or are documentation addresses already."""
    if ip == "0.0.0.0" or ip.startswith(("127.", "255.")):
        return True
    return any(ipaddress.ip_address(ip) in ipaddress.ip_network(n) for n in DOC_NETWORKS)


def valid_ipv4(ip: str) -> bool:
    try:
        ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return True


def valid_ipv6(text: str) -> bool:
    if not re.search(r"[0-9A-Fa-f]", text) or text.count(":") < 2 or ("::" not in text and text.count(":") != 7):
        return False
    try:
        ipaddress.IPv6Address(text)
    except ValueError:
        return False
    return True


@dataclass
class CaptureSet:
    name: str
    texts: dict[str, str]  # fixture name -> raw text (the five text fixtures)
    hooks: dict[str, Any]  # every appGet.cgi key captured, merged
    hook_conflicts: int = 0


@dataclass
class Mapper:
    """Real value -> placeholder, built from every set before any file is written."""

    macs: dict[str, str] = field(default_factory=dict)  # canonical (upper, colons) -> placeholder (upper)
    lan_ips: dict[str, str] = field(default_factory=dict)
    wan_ips: dict[str, str] = field(default_factory=dict)
    ipv6: dict[str, str] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)
    ssids: dict[str, str] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)
    hostnames: dict[str, str] = field(default_factory=dict)
    vendors: dict[str, str] = field(default_factory=dict)  # casefolded, stripped real vendor -> "Vendor N"
    vendor_originals: set[str] = field(default_factory=set)  # every real spelling, stripped, for the leak check
    unreviewed: set[str] = field(default_factory=set)  # key names whose text nobody reviewed (never values)

    # --- lookups ---------------------------------------------------------------------------------------------

    def mac(self, real: str) -> str:
        if canonical_mac(real).startswith("AA:BB:CC:00:00:"):  # already a placeholder (a second scrub pass)
            return real
        placeholder = self.macs[canonical_mac(real)]
        # Keep the source's letter case; parsers must not depend on it.
        return placeholder.lower() if any(c.islower() for c in real) else placeholder

    def ipv4(self, real: str) -> str:
        if keep_ipv4(real):
            return real
        return self.lan_ips.get(real) or self.wan_ips[real]

    def scrub(self, text: str) -> str:
        """Replace every MAC, known bare MAC, IPv4, and IPv6 address in free text."""
        text = MAC_COLON.sub(lambda m: self.mac(m.group(1)), text)
        bare = {canonical_mac(r).replace(":", ""): p.replace(":", "") for r, p in self.macs.items()}
        text = HEX12.sub(lambda m: bare.get(m.group(1).upper(), m.group(1)), text)
        text = IPV4.sub(lambda m: self.ipv4(m.group(1)) if valid_ipv4(m.group(1)) else m.group(1), text)
        return IPV6_CANDIDATE.sub(
            lambda m: self.ipv6.get(m.group(1).lower(), m.group(1)) if valid_ipv6(m.group(1)) else m.group(1), text
        )

    def vendor(self, value: str) -> str | None:
        """The placeholder for a vendor string, or for a name that equals one in any case; ``None`` if it is neither."""
        return self.vendors.get(value.strip().casefold())

    def add_vendor(self, value: str) -> str:
        key = value.strip().casefold()
        self.vendor_originals.add(value.strip())
        return self.vendors.setdefault(key, f"Vendor {len(self.vendors) + 1}")

    def value(self, key: str, value: str) -> str:
        """The placeholder for one string value, decided by its key, then by its shape."""
        if value == "":
            return value
        if MAC_FULL.match(value):
            return self.mac(value)
        if key == VENDOR_KEY:
            return self.vendor(value) or self.add_vendor(value)
        if key in NAME_KEYS:
            if placeholder := self.vendor(value):
                return placeholder
            return self.names.setdefault(value, f"client-{len(self.names) + 1:02d}")
        if is_ssid_key(key):
            return self.ssids.setdefault(value, f"example-ssid-{len(self.ssids) + 1}")
        if key in LABEL_KEYS:
            return self.labels.setdefault(value, f"node-{len(self.labels) + 1}")
        if key in HOSTNAME_KEYS:
            return self.hostnames.setdefault(value, HOSTNAME_PLACEHOLDER)
        if key == "firmver":  # a dotted version (3.0.0.6) that looks like an address
            if not DOTTED_VERSION.match(value):
                self.unreviewed.add(key)
            return value
        out = self.scrub(value)
        if LETTER.search(out) and not self._text_ok(key, out):
            self.unreviewed.add(key)
        return out

    @staticmethod
    def _text_ok(key: str, value: str) -> bool:
        if key in TEXT_OK:
            return True
        radio = RADIO_KEY.match(key)
        if radio and radio.group(1) in TEXT_OK_RADIO_SUFFIXES:
            return True
        return all(PLACEHOLDER_PART.match(part) for part in re.split(r"[\s,;]+", value) if LETTER.search(part))


# --- reading ---------------------------------------------------------------------------------------------------


def read_set(directory: Path) -> CaptureSet:
    texts = {}
    for fixture, raw in TEXT_SOURCES.items():
        path = directory / raw
        if not path.is_file():
            raise Refused(f"{directory.name}: missing capture file for {fixture}")
        texts[fixture] = path.read_text(encoding="utf-8")
    hooks: dict[str, Any] = {}
    conflicts = 0
    for path in sorted(directory.glob(HOOK_GLOB)):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except json.JSONDecodeError as err:
            raise Refused(f"{directory.name}: a hook capture is not JSON") from err
        for key, value in data.items():
            if key in hooks and hooks[key] != value:
                conflicts += 1
                continue
            hooks.setdefault(key, value)
    return CaptureSet(directory.name, texts, hooks, conflicts)


def select_hooks(hooks: Mapping[str, Any]) -> tuple[dict[str, dict[str, Any]], int, int]:
    """Split the merged hook keys into the four hook fixtures; return them, the dropped count, the secret count."""
    out: dict[str, dict[str, Any]] = {name: {} for name in ("hook_main.json", "hook_identity.json")}
    out |= {name: {} for name in ("hook_wan.json", "hook_wlan.json")}
    dropped = secrets = 0
    for key, value in hooks.items():
        if SECRET_KEY.search(key):
            secrets += 1
            continue
        if key in MAIN_HOOKS:
            out["hook_main.json"][key] = value
        elif key in IDENTITY_KEYS:
            out["hook_identity.json"][key] = value
        elif key == "get_wan_unit" or (key in READ_NVRAM_KEYS and not key.startswith("wl")):
            out["hook_wan.json"][key] = value
        elif key in READ_NVRAM_KEYS:
            out["hook_wlan.json"][key] = value
        else:
            dropped += 1
    return out, dropped, secrets


# --- building the map ------------------------------------------------------------------------------------------


def iter_json_strings(text: str) -> Iterable[tuple[str | None, str, bool]]:
    """(key context, decoded string, is_key) for every double-quoted string in JSON-like text."""
    key: str | None = None
    for m in JSON_STRING.finditer(text):
        decoded = json.loads(f'"{m.group(1)}"')
        if m.group(2) is not None:
            key = decoded
            yield None, decoded, True
        else:
            yield key, decoded, False


def iter_hook_values(data: Mapping[str, Any]) -> Iterable[tuple[str, str]]:
    """(key, value as text) for every leaf of a hook answer; nested answers (cpu_usage) give their inner keys."""
    for k, v in data.items():
        if isinstance(v, Mapping):
            yield from iter_hook_values(v)
        elif isinstance(v, str):
            yield k, v
        else:
            yield k, json.dumps(v)


def build_mapper(sets: list[tuple[CaptureSet, dict[str, dict[str, Any]]]]) -> Mapper:
    m = Mapper()
    seed_macs: list[str] = []
    seed_ips: list[str] = []
    all_macs: set[str] = set()
    lan: set[str] = set()
    wan: set[str] = set()
    v6: set[str] = set()

    def note_text(text: str) -> None:
        all_macs.update(canonical_mac(x) for x in MAC_COLON.findall(text))
        for ip in IPV4.findall(text):
            if valid_ipv4(ip) and not keep_ipv4(ip):
                (wan if ipaddress.ip_address(ip).is_global else lan).add(ip)
        v6.update(x.lower() for x in IPV6_CANDIDATE.findall(text) if valid_ipv6(x))

    for capture, hooks in sets:
        onboarding = parse_onboarding(capture.texts["onboarding.txt"])
        for node in onboarding["nodes"]:
            mac = canonical_mac(str(node.get("mac", "")))
            if MAC_FULL.match(mac) and mac not in seed_macs:
                seed_macs.append(mac)
            ip = str(node.get("ip", ""))
            if valid_ipv4(ip) and not keep_ipv4(ip) and ip not in seed_ips:
                seed_ips.append(ip)
            for label in (node.get("alias"), (node.get("config") or {}).get("misc", {}).get("cfg_alias")):
                if isinstance(label, str) and label and not MAC_FULL.match(label) and label not in m.labels:
                    m.labels[label] = f"node-{len(m.labels) + 1}"
        for fixture in ("onboarding.txt", "update_clients.txt", "port_status.json", "firmware.txt", "devicemap.xml"):
            note_text(capture.texts[fixture])
        for data in hooks.values():
            for key, value in iter_hook_values(data):
                if key != "firmver":
                    note_text(value)
                if key in HOSTNAME_KEYS and value:
                    m.hostnames.setdefault(value, HOSTNAME_PLACEHOLDER)

    for i, mac in enumerate([*seed_macs, *sorted(all_macs - set(seed_macs))], start=1):
        m.macs[mac] = f"AA:BB:CC:00:00:{i:02X}"
    for i, ip in enumerate([*seed_ips, *sorted(lan - set(seed_ips), key=ipaddress.IPv4Address)], start=1):
        m.lan_ips[ip] = f"192.0.2.{i}"
    for i, ip in enumerate(sorted(wan, key=ipaddress.IPv4Address), start=1):
        m.wan_ips[ip] = f"203.0.113.{i}"
    for i, ip in enumerate(sorted(v6), start=1):
        m.ipv6[ip] = f"2001:db8::{i:x}"
    if len(m.macs) > 255 or len(m.lan_ips) > 254 or len(m.wan_ips) > 254:
        raise Refused("more addresses than one placeholder block holds")

    # Names and SSIDs in a stable order: names by placeholder MAC of the record, SSIDs as the files list them.
    def add_ssid(value: str) -> None:
        if value and value not in m.ssids:
            m.ssids[value] = f"example-ssid-{len(m.ssids) + 1}"

    for _capture, hooks in sets:
        for key, value in iter_hook_values(hooks["hook_wlan.json"]):
            if is_ssid_key(key):
                add_ssid(value)
    for capture, _ in sets:
        for fixture in ("onboarding.txt", "update_clients.txt"):
            for key, value, is_key in iter_json_strings(capture.texts[fixture]):
                if not is_key and key and is_ssid_key(key):
                    add_ssid(value)
    # Vendors first (names that equal one are not client names), in the same order: records sorted by placeholder MAC.
    for capture, _ in sets:
        records = parse_update_clients(capture.texts["update_clients.txt"])
        for mac in sorted(records, key=lambda x: m.macs[x]):
            vendor = str(records[mac].get(VENDOR_KEY) or "").strip()
            if vendor:
                m.add_vendor(vendor)
    for capture, _ in sets:
        records = parse_update_clients(capture.texts["update_clients.txt"])
        for mac in sorted(records, key=lambda x: m.macs[x]):
            for key in ("nickName", "name"):
                value = str(records[mac].get(key) or "")
                if value and not m.vendor(value) and not MAC_FULL.match(value) and value not in m.names:
                    m.names[value] = f"client-{len(m.names) + 1:02d}"
    return m


# --- rewriting -------------------------------------------------------------------------------------------------


def rewrite_json_text(text: str, m: Mapper) -> str:
    out: list[str] = []
    pos = 0
    key: str | None = None
    for match in JSON_STRING.finditer(text):
        out.append(text[pos : match.start()])
        raw, colon = match.group(1), match.group(2)
        decoded = json.loads(f'"{raw}"')
        if colon is not None:
            key = decoded
            new = m.mac(decoded) if MAC_FULL.match(decoded) else decoded
        else:
            new = m.value(key or "", decoded)
        out.append('"' + (raw if new == decoded else json.dumps(new, ensure_ascii=False)[1:-1]) + '"' + (colon or ""))
        pos = match.end()
    out.append(text[pos:])
    rewritten = "".join(out)
    # Single-quoted JS literals (cfg_note = '3') are left as they are, so they must hold no text.
    for literal in SINGLE_QUOTED.findall(rewritten):
        if LETTER.search(m.scrub(literal)):
            m.unreviewed.add("<single-quoted literal>")
    return m.scrub(rewritten)


def rewrite_hook(data: Mapping[str, Any], m: Mapper) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, Mapping):
            out[key] = rewrite_hook(value, m)
        elif isinstance(value, str):
            out[key] = m.value(key, value)
        else:
            out[key] = value
    return out


def dump_hook(data: Mapping[str, Any]) -> str:
    """The router's own layout: one key per line inside braces."""
    lines = [f"{json.dumps(k)}:{json.dumps(v, ensure_ascii=False)}" for k, v in data.items()]
    return "{\n" + ",\n".join(lines) + "\n}\n"


def rewrite_firmware(text: str, m: Mapper) -> str:
    out = m.scrub(text)
    for literal in SINGLE_QUOTED.findall(out):
        if literal and LETTER.search(literal) and not FIRMWARE_VERSION.match(literal):
            m.unreviewed.add("detect_firmware.asp literal")
    return out


def rewrite_devicemap(text: str, m: Mapper) -> str:
    out = m.scrub(text)
    for _tag, content in XML_TEXT.findall(out):
        for part in content.split(";"):
            key, _, value = part.partition("=")
            checked = value if _ else key
            if LETTER.search(checked) and not (_ and key in DEVICEMAP_TEXT_OK):
                m.unreviewed.add(f"devicemap {key if _ else '<bare value>'}")
    return out


# --- checking --------------------------------------------------------------------------------------------------


def originals(m: Mapper) -> dict[str, set[str]]:
    """What must not survive, by category, lowercased for a case-insensitive search."""
    macs = set()
    for mac in m.macs:
        macs.update({mac.lower(), mac.lower().replace(":", ""), mac.lower().replace(":", "-")})
    hostname_parts = {h.lower() for h in m.hostnames} | {h.split(".")[0].lower() for h in m.hostnames}
    return {
        "mac": macs,
        "ipv4": {ip for ip in (*m.lan_ips, *m.wan_ips)},
        "ipv6": set(m.ipv6),
        "name": {n.lower() for n in m.names},
        "ssid": {s.lower() for s in m.ssids},
        "label": {label.lower() for label in m.labels},
        "vendor": {v.lower() for v in m.vendor_originals},
        "hostname": hostname_parts,
    }


def leaks(text: str, m: Mapper) -> dict[str, int]:
    """Original values still present, by category (counts only). Vendor strings are not exempt: none may stay."""
    lowered = text.lower()
    addresses = set(IPV4.findall(text))
    # Short values (a vendor such as "LG" included) are matched as whole string values only, so a client called
    # "Mac" is not the key "mac" and "LG" is not the start of an unrelated word.
    quoted = {x.group(1).lower() for x in JSON_STRING.finditer(text) if x.group(2) is None}
    quoted |= set(SINGLE_QUOTED.findall(lowered))
    found: dict[str, int] = {}
    for category, values in originals(m).items():
        hits = 0
        for value in values:
            if category == "ipv4":
                hits += value in addresses
            elif len(value) >= 5:
                hits += value in lowered
            else:
                hits += value in quoted
        if hits:
            found[category] = hits
    return found


def structural_problems(text: str) -> list[str]:
    problems = []
    if [x for x in MAC_COLON.findall(text) if not x.upper().startswith("AA:BB:CC:00:00:")]:
        problems.append("a MAC outside AA:BB:CC:00:00:xx")
    # The identity hook's firmver is a dotted version (3.0.0.6), not an address.
    if [ip for ip in IPV4.findall(FIRMVER.sub("", text)) if valid_ipv4(ip) and not keep_ipv4(ip)]:
        problems.append("an IPv4 address outside the documentation ranges")
    for x in JSON_STRING.finditer(text):
        if x.group(2) is not None and SECRET_KEY.search(x.group(1)):
            after = text[x.end() : x.end() + 200].lstrip()
            if not after.startswith(('""', "null")):
                problems.append("a secret-shaped key with a value")
    return problems


FIDELITY: dict[str, Callable[[str], int]] = {
    "onboarding.txt": lambda t: (
        len(parse_onboarding(t)["nodes"]) * 1000
        + sum(len(c) for n in parse_onboarding(t)["attached"].values() for c in n.values())
    ),
    "update_clients.txt": lambda t: len(parse_update_clients(t)),
    "port_status.json": lambda t: sum(len(p) for p in parse_port_status(t).values()),
    "firmware.txt": lambda t: len(parse_firmware(t)),
    "devicemap.xml": lambda t: len(parse_devicemap(t)),
}


def sanitise(src: Path) -> tuple[dict[str, dict[str, str]], Mapper, dict[str, Any]]:
    """Every set under ``src`` -> fixture name -> sanitised text. Raises ``Refused`` on any failed check."""
    directories = sorted(p for p in src.iterdir() if p.is_dir())
    if not directories:
        raise Refused("no capture sets under SRC")
    sets = []
    stats: dict[str, Any] = {"hook_keys_dropped": 0, "secret_keys_dropped": 0, "hook_conflicts": 0}
    for directory in directories:
        capture = read_set(directory)
        hooks, dropped, secrets = select_hooks(capture.hooks)
        stats["hook_keys_dropped"] += dropped
        stats["secret_keys_dropped"] += secrets
        stats["hook_conflicts"] += capture.hook_conflicts
        sets.append((capture, hooks))
    m = build_mapper(sets)

    result: dict[str, dict[str, str]] = {}
    for capture, hooks in sets:
        files: dict[str, str] = {}
        for fixture in ("onboarding.txt", "update_clients.txt", "port_status.json"):
            files[fixture] = rewrite_json_text(capture.texts[fixture], m)
        files["firmware.txt"] = rewrite_firmware(capture.texts["firmware.txt"], m)
        files["devicemap.xml"] = rewrite_devicemap(capture.texts["devicemap.xml"], m)
        for fixture, data in hooks.items():
            files[fixture] = dump_hook(rewrite_hook(data, m))
        result[capture.name] = files

    if m.unreviewed:
        raise Refused(f"text under unreviewed keys: {', '.join(sorted(m.unreviewed))}")
    for set_name, files in result.items():
        capture = next(c for c, _ in sets if c.name == set_name)
        for fixture, text in files.items():
            found = leaks(text, m)
            if found:
                raise Refused(f"{set_name}/{fixture}: original values left: {found}")
            problems = structural_problems(text)
            if problems:
                raise Refused(f"{set_name}/{fixture}: {'; '.join(sorted(set(problems)))}")
            if fixture in FIDELITY and FIDELITY[fixture](text) != FIDELITY[fixture](capture.texts[fixture]):
                raise Refused(f"{set_name}/{fixture}: parses differently after sanitising")
            if fixture.startswith("hook_"):
                parse_hook(text)
    return result, m, stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("src", type=Path, help="directory of capture sets (outside the repo)")
    parser.add_argument("dst", type=Path, help="fixtures directory; DST/<set>/ is written")
    args = parser.parse_args(argv)
    try:
        result, m, stats = sanitise(args.src)
    except Refused as err:
        print(f"refused, nothing written: {err}", file=sys.stderr)
        return 1
    for set_name, files in result.items():
        out = args.dst / set_name
        out.mkdir(parents=True, exist_ok=True)
        for fixture, text in files.items():
            (out / fixture).write_text(text, encoding="utf-8")
        print(f"{set_name}: {len(files)} files written")
    print(
        f"mapped: {len(m.macs)} MACs, {len(m.lan_ips)} LAN IPv4, {len(m.wan_ips)} WAN IPv4, {len(m.ipv6)} IPv6, "
        f"{len(m.names)} client names, {len(m.ssids)} SSIDs, {len(m.labels)} node labels, "
        f"{len(m.hostnames)} hostnames, {len(m.vendors)} vendors"
    )
    print(
        f"hook keys: {stats['secret_keys_dropped']} secret-shaped dropped, {stats['hook_keys_dropped']} off the "
        f"allowlist dropped, {stats['hook_conflicts']} duplicate keys with differing values (first kept)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
