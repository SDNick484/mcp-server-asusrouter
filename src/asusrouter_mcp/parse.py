"""Turn the router's response text into plain dicts. The only module that imports the ``asusrouter`` library.

Each parser hands the text to a reader for that endpoint, reshapes the result a little, and drops every key the deny
rule (``allowlist.SECRET_KEY``) matches before anything reaches the cache. The reader is the library's
(``asusrouter.modules.endpoint.get_endpoint_reader``), except for ``update_clients.asp`` and ``ajax_status.xml``:
asusrouter 2.x has no reader for those, so this module owns them (``_LOCAL_READERS``). Both follow the 1.21 readers
(asusrouter 1.21.4, Apache-2.0, ``modules/endpoint/update_clients.py``, ``devicemap.py``, and ``devicemap_const.py``).
Nothing here constructs the library's ``AsusRouter`` or connection objects: the connection writes to the router and
probes tool endpoints on its own, so only the readers are used. Where the library's own processing is wrong on current
firmware (guest flag, band labels), ``derive.py`` works from these raw dicts instead.

A reader that fails, or returns nothing where the endpoint always answers with something, becomes
``ParseFailed(endpoint)``. Its message names the endpoint only, never the body. The library's JSON reader logs the
whole body at ERROR when it cannot decode it, so its loggers are kept quiet here. One failure is told apart for
``data.py``: a client page that carries no data by design (``ClientListStub``), whose records come from
``parse_clientlist_hook`` instead.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from typing import Any, TypeVar, cast

import xmltodict
from asusrouter.modules.endpoint import AREndpoint, get_endpoint_reader, get_endpoint_request_type

from .allowlist import READ_ENDPOINTS, SECRET_KEY
from .errors import ParseFailed

T = TypeVar("T")

# Above CRITICAL: nothing the library logs can carry a response body into our logs (stderr is all we have, and
# a body can hold client names and addresses). Child loggers inherit this level unless one sets its own.
logging.getLogger("asusrouter").setLevel(logging.CRITICAL + 1)

# The endpoints the parsers below read. The library's enum also holds the login, logout, and write endpoints.
_PARSED_ENDPOINTS = (
    AREndpoint.FETCH_ONBOARDING,
    AREndpoint.FETCH_CLIENTS_UPDATE,
    AREndpoint.FETCH_PORT_STATUS,
    AREndpoint.FETCH_FIRMWARE_UPDATE,
    AREndpoint.FETCH_DEVICEMAP,
    AREndpoint.FETCH_DATA,
)

# The HTTP method the library uses for each endpoint we read (it POSTs everything except a few it marks as GET).
# The client mirrors this as a constant of its own; tests/test_compat.py holds the two to the library.
LIBRARY_REQUEST_TYPES: Mapping[str, str] = {
    endpoint.value: str(get_endpoint_request_type(endpoint))
    for endpoint in _PARSED_ENDPOINTS
    if endpoint.value in READ_ENDPOINTS
}

_MAC = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")
_EMPTY_OBJECT = re.compile(r"^\s*\{\s*\}\s*$")


def strip_secrets(obj: T) -> T:
    """A copy of ``obj`` without any dict key the deny rule matches, at any depth (lists included)."""
    if isinstance(obj, dict):
        kept = {k: strip_secrets(v) for k, v in obj.items() if not (isinstance(k, str) and SECRET_KEY.search(k))}
        return cast(T, kept)
    if isinstance(obj, list):
        return cast(T, [strip_secrets(v) for v in obj])
    return obj


class ClientListStub(ParseFailed):
    """Internal: ``update_clients.asp`` answered with the page that carries no client data, so the records are in the
    ``get_clientlist`` hook instead. ``data.py`` acts on it; anywhere else it is an ordinary parse failure."""

    def __init__(self) -> None:
        super().__init__(AREndpoint.FETCH_CLIENTS_UPDATE.value)


# --- the two readers asusrouter 2.x dropped ------------------------------------------------------------------------

# The readers and devicemap tables in this section are derived from asusrouter 1.21.4
# (https://github.com/Vaskivskyi/asusrouter), licensed under the Apache License 2.0: see LICENSES/Apache-2.0.txt.
# Modified here: rewritten as local functions, legacy staticList branch dropped, single elements read as one value,
# and the stub check (is_hook_stub) only applies to a page without an originData assignment.

# The page's data is a JavaScript object between these two assignments, with its two top-level keys unquoted.
_CLIENTS_OBJECT = re.compile(r"originData = (.*)networkmap_fullscan = ")

# ASSUMPTION AR-016: the call newer firmware's page makes to load the clients it does not carry. client.py knows the
# same marker, so that the page is not taken for the login page.
_CLIENTS_STUB_MARKER = "httpApi.hookGet"
_CLIENTS_ASSIGNMENT = re.compile(r"\boriginData\s*=")


def _is_client_list_stub(text: str) -> bool:
    """The page has the marker and assigns no ``originData``. With both, it is a data page that could not be read."""
    return _CLIENTS_STUB_MARKER in text and _CLIENTS_ASSIGNMENT.search(text) is None


def _read_update_clients(text: str) -> dict[str, Any]:
    """``update_clients.asp`` as current firmware writes it. A page without the object is an empty answer."""
    match = _CLIENTS_OBJECT.search(text.replace("\n", ""))
    if match is None:
        return {}
    body = match.group(1).replace("fromNetworkmapd", '"fromNetworkmapd"').replace("nmpClient :", '"nmpClient" :')
    # The library's JSON reader (its reader for appGet.cgi), which repairs the malformed JSON routers emit.
    data: dict[str, Any] = get_endpoint_reader(AREndpoint.FETCH_DATA)(body)
    return data


# Devicemap elements whose values are known by position: (group, element, names).
_DEVICEMAP_BY_INDEX: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("wan", "wan", ("status", "sbstatus", "auxstatus")),
    ("wan0", "first_wan", ("status", "sbstatus", "auxstatus")),
    ("wan1", "second_wan", ("status", "sbstatus", "auxstatus")),
    ("usb", "usb", ("status",)),
)

# Devicemap elements that hold ``name=value``: (group, element, names).
_DEVICEMAP_BY_KEY: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "wan",
        "wan",
        (
            "monoClient",
            "wlc_state",
            "wlc_sbstate",
            "wifi_hw_switch",
            "ddnsRet",
            "ddnsUpdate",
            "wan_line_state",
            "wlan0_radio_flag",
            "wlan1_radio_flag",
            "wlan2_radio_flag",
            "data_rate_info_2g",
            "data_rate_info_5g",
            "data_rate_info_5g_2",
            "wan_diag_state",
            "active_wan_unit",
            "wlc0_state",
            "wlc1_state",
            "rssi_2g",
            "rssi_5g",
            "rssi_5g_2",
            "link_internet",
            "wlc2_state",
            "le_restart_httpd",
        ),
    ),
    (
        "vpn",
        "vpn",
        (
            "vpnc_proto",
            "vpnc_state_t",
            "vpnc_sbstate_t",
            "vpn_client1_state",
            "vpn_client2_state",
            "vpn_client3_state",
            "vpn_client4_state",
            "vpn_client5_state",
            "vpnd_state",
            "vpn_client1_errno",
            "vpn_client2_errno",
            "vpn_client3_errno",
            "vpn_client4_errno",
            "vpn_client5_errno",
            "vpn_server1_state",
            "vpn_server2_state",
        ),
    ),
    ("sys", "sys", ("uptimeStr",)),
    ("qtn", "qtn", ("qtn_state",)),
    ("usb", "usb", ("modem_enable",)),
    ("wan0", "wan", ("wan0_enable", "wan0_realip_state", "wan0_ipaddr", "wan0_realip_ip")),
    ("wan1", "wan", ("wan1_enable", "wan1_realip_state", "wan1_ipaddr", "wan1_realip_ip")),
    (
        "sim",
        "sim",
        (
            "sim_state",
            "sim_signal",
            "sim_operation",
            "sim_isp",
            "roaming",
            "roaming_imsi",
            "sim_imsi",
            "g3err_pin",
            "pin_remaining_count",
            "modem_act_provider",
            "rx_bytes",
            "tx_bytes",
            "modem_sim_order",
        ),
    ),
    ("dhcp", "dhcp", ("dnsqmode",)),
    ("diag", "diag", ("diag_dblog_enable", "diag_dblog_remaining")),
)

# These arrive wrapped in double quotes.
_DEVICEMAP_QUOTED = ("data_rate_info_2g", "data_rate_info_5g", "data_rate_info_5g_2")


def _elements(value: Any) -> list[Any]:
    """``xmltodict`` gives an element that occurs once as itself and a repeated one as a list."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _read_devicemap(text: str) -> dict[str, Any]:
    """``ajax_status.xml`` as groups of named values: every group present, empty values ``None``, and the group's own
    prefix taken off each name (``wan0_ipaddr`` is ``ipaddr`` in ``wan0``). Anything that is not a devicemap with
    content is an empty answer.
    """
    # xmltodict refuses entity declarations unless told otherwise; leave that default alone.
    root = xmltodict.parse(text).get("devicemap")
    if not isinstance(root, dict):
        return {}

    groups: dict[str, dict[str, Any]] = {}
    for group, element, names in _DEVICEMAP_BY_INDEX:
        groups.setdefault(group, {}).update(zip(names, _elements(root.get(element)), strict=False))
    for group, element, names in _DEVICEMAP_BY_KEY:
        values = groups.setdefault(group, {})
        lines = _elements(root.get(element))
        for name in names:
            # The first line that contains the name, as the 1.21 reader matched it.
            for line in lines:
                if name in line:
                    values[name] = line.replace(f"{name}=", "")
                    break

    for name in _DEVICEMAP_QUOTED:
        if name in groups["wan"]:
            groups["wan"][name] = groups["wan"][name].replace('"', "")

    return {
        group: {
            (key.replace(f"{group}_", "") if key.startswith(f"{group}_") else key): (None if value == "" else value)
            for key, value in values.items()
        }
        for group, values in groups.items()
    }


_LOCAL_READERS: Mapping[AREndpoint, Callable[[str], dict[str, Any]]] = {
    AREndpoint.FETCH_CLIENTS_UPDATE: _read_update_clients,
    AREndpoint.FETCH_DEVICEMAP: _read_devicemap,
}


def _read(endpoint: AREndpoint, text: str) -> dict[str, Any]:
    try:
        reader = _LOCAL_READERS.get(endpoint) or get_endpoint_reader(endpoint)
        data = reader(text)
    except Exception as err:  # any reader failure; the message must not carry the body
        raise ParseFailed(endpoint.value) from err
    if not isinstance(data, dict):
        raise ParseFailed(endpoint.value)
    return strip_secrets(data)


def _guard(endpoint: AREndpoint, build: Callable[[], T]) -> T:
    """Run ``build``; a shape the code did not expect (wrong type, missing key) is a parse failure too."""
    try:
        return build()
    except (KeyError, IndexError, TypeError, AttributeError, ValueError) as err:
        raise ParseFailed(endpoint.value) from err


def _first(value: Any) -> Any:
    """The router wraps most onboarding variables in a one-item list."""
    if isinstance(value, list):
        return value[0] if value else {}
    return value


def _mac_list(value: Any) -> list[str]:
    return [str(m).upper() for m in value if isinstance(m, str) and _MAC.match(m)]


def parse_onboarding(text: str) -> dict[str, Any]:
    """``ajax_onboarding.asp``: AiMesh nodes and which clients are attached to which node, over which connection.

    - ``nodes``: the node records of ``get_cfg_clientlist`` as the router sends them (router first).
    - ``attached``: from ``get_allclientlist``, node MAC -> connection key (``2G_1``, ``5G_2``, ``6G_1``,
      ``wired_mac``, ...) -> client MACs. Every MAC is uppercase.
    - ``wired``: from ``get_wiredclientlist``, node MAC -> client MACs.
    - ``wireless``: from ``get_wclientlist``, node MAC -> connection key -> client MACs.
    """
    endpoint = AREndpoint.FETCH_ONBOARDING
    data = _read(endpoint, text)
    if "get_cfg_clientlist" not in data:
        raise ParseFailed(endpoint.value)

    def build() -> dict[str, Any]:
        nodes = [n for n in _first(data["get_cfg_clientlist"]) if isinstance(n, dict)]
        attached: dict[str, dict[str, list[str]]] = {}
        for node_mac, connections in (_first(data.get("get_allclientlist")) or {}).items():
            per_key = {key: _mac_list(clients) for key, clients in connections.items() if isinstance(clients, dict)}
            attached[str(node_mac).upper()] = {key: macs for key, macs in per_key.items() if macs}
        wired = {
            str(node_mac).upper(): _mac_list(clients)
            for node_mac, clients in (_first(data.get("get_wiredclientlist")) or {}).items()
        }
        wireless = {
            str(node_mac).upper(): {key: _mac_list(clients) for key, clients in connections.items()}
            for node_mac, connections in (_first(data.get("get_wclientlist")) or {}).items()
        }
        return {"nodes": nodes, "attached": attached, "wired": wired, "wireless": wireless}

    return _guard(endpoint, build)


def _client_records(records: Mapping[Any, Any]) -> dict[str, dict[str, Any]]:
    """Uppercase MAC -> record; every other key and value dropped."""
    return {
        str(mac).upper(): record
        for mac, record in records.items()
        if isinstance(mac, str) and _MAC.match(mac) and isinstance(record, dict)
    }


def parse_update_clients(text: str) -> dict[str, dict[str, Any]]:
    """``update_clients.asp``: uppercase MAC -> the raw client record from ``fromNetworkmapd[0]``.

    Keys that are not MACs (``maclist``, ``ClientAPILevel``) are dropped. Raises ``ClientListStub`` when the page is
    the one that loads its clients through the ``get_clientlist`` hook.
    """
    endpoint = AREndpoint.FETCH_CLIENTS_UPDATE
    data = _read(endpoint, text)
    if "fromNetworkmapd" not in data:
        raise ClientListStub if _is_client_list_stub(text) else ParseFailed(endpoint.value)
    return _guard(endpoint, lambda: _client_records(_first(data["fromNetworkmapd"])))


def parse_clientlist_hook(text: str) -> dict[str, dict[str, Any]]:
    """``appGet.cgi`` ``get_clientlist()``: what ``parse_update_clients`` returns, from the hook's object, which is
    taken to hold the same records as ``fromNetworkmapd[0]`` (ASSUMPTION AR-016)."""
    endpoint = AREndpoint.FETCH_DATA
    records = _read(endpoint, text).get("get_clientlist")
    if not isinstance(records, dict):
        raise ParseFailed(endpoint.value)
    return _client_records(records)


def parse_port_status(text: str) -> dict[str, dict[str, dict[str, Any]]]:
    """``get_port_status.cgi?node_mac=all``: uppercase node MAC -> port id (``W0``, ``L1``, ``U1``) -> fields."""
    endpoint = AREndpoint.FETCH_PORT_STATUS
    data = _read(endpoint, text)
    if not isinstance(data.get("port_info"), dict):
        raise ParseFailed(endpoint.value)

    def build() -> dict[str, dict[str, dict[str, Any]]]:
        return {
            str(node_mac).upper(): {str(port): dict(fields) for port, fields in ports.items()}
            for node_mac, ports in data["port_info"].items()
        }

    return _guard(endpoint, build)


def parse_firmware(text: str) -> dict[str, Any]:
    """``detect_firmware.asp``: the router's firmware check state (``webs_state_*``), as the router names it."""
    endpoint = AREndpoint.FETCH_FIRMWARE_UPDATE
    data = _read(endpoint, text)
    if not any(key.startswith("webs_state_") for key in data):
        raise ParseFailed(endpoint.value)
    return data


def parse_devicemap(text: str) -> dict[str, Any]:
    """``ajax_status.xml``: the devicemap groups (``wan``, ``wan0``, ``sys``, ...)."""
    endpoint = AREndpoint.FETCH_DEVICEMAP
    data = _read(endpoint, text)
    if not data:
        raise ParseFailed(endpoint.value)
    return data


def parse_hook(text: str) -> dict[str, Any]:
    """``appGet.cgi``: one key per hook call or nvram key. An empty object is an empty answer, not a failure."""
    endpoint = AREndpoint.FETCH_DATA
    data = _read(endpoint, text)
    if not data and not _EMPTY_OBJECT.match(text.lstrip("﻿")):
        raise ParseFailed(endpoint.value)
    return data
