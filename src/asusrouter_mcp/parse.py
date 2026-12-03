"""Turn the router's response text into plain dicts. The only module that imports the ``asusrouter`` library.

Each parser hands the text to the library's reader for that endpoint (``asusrouter.modules.endpoint.read``, which
dispatches to the per-endpoint ``read`` functions), reshapes the result a little, and drops every key the deny rule
(``allowlist.SECRET_KEY``) matches before anything reaches the cache. Nothing here constructs the library's
``AsusRouter`` or ``Connection``: the connection object writes to the router and probes tool endpoints on its own, so
only the readers are used. Where the library's own processing is wrong on current firmware (guest flag, band
labels), ``derive.py`` works from these raw dicts instead.

A reader that fails, or returns nothing where the endpoint always answers with something, becomes
``ParseFailed(endpoint)``. Its message names the endpoint only, never the body. The library's JSON reader logs the
whole body at ERROR when it cannot decode it, so its loggers are kept quiet here.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from typing import Any, TypeVar, cast

from asusrouter.modules.endpoint import Endpoint, get_request_type, read

from .allowlist import READ_ENDPOINTS, SECRET_KEY
from .errors import ParseFailed

T = TypeVar("T")

# Above CRITICAL: nothing the library logs can carry a response body into our logs (stderr is all we have, and
# a body can hold client names and addresses). Child loggers inherit this level unless one sets its own.
logging.getLogger("asusrouter").setLevel(logging.CRITICAL + 1)

# The HTTP method the library uses for each endpoint we read (it POSTs everything except a few it forces to GET).
# The client mirrors this as a constant of its own; tests/test_compat.py holds the two to the library.
LIBRARY_REQUEST_TYPES: Mapping[str, str] = {
    endpoint.value: str(get_request_type(endpoint)) for endpoint in Endpoint if endpoint.value in READ_ENDPOINTS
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


def _read(endpoint: Endpoint, text: str) -> dict[str, Any]:
    try:
        data = read(endpoint, text)
    except Exception as err:  # any reader failure; the message must not carry the body
        raise ParseFailed(endpoint.value) from err
    if not isinstance(data, dict):
        raise ParseFailed(endpoint.value)
    return strip_secrets(data)


def _guard(endpoint: Endpoint, build: Callable[[], T]) -> T:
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
    endpoint = Endpoint.ONBOARDING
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


def parse_update_clients(text: str) -> dict[str, dict[str, Any]]:
    """``update_clients.asp``: uppercase MAC -> the raw client record from ``fromNetworkmapd[0]``.

    Keys that are not MACs (``maclist``, ``ClientAPILevel``) are dropped.
    """
    endpoint = Endpoint.UPDATE_CLIENTS
    data = _read(endpoint, text)
    if "fromNetworkmapd" not in data:
        raise ParseFailed(endpoint.value)

    def build() -> dict[str, dict[str, Any]]:
        records = _first(data["fromNetworkmapd"])
        return {
            str(mac).upper(): record
            for mac, record in records.items()
            if isinstance(mac, str) and _MAC.match(mac) and isinstance(record, dict)
        }

    return _guard(endpoint, build)


def parse_port_status(text: str) -> dict[str, dict[str, dict[str, Any]]]:
    """``get_port_status.cgi?node_mac=all``: uppercase node MAC -> port id (``W0``, ``L1``, ``U1``) -> fields."""
    endpoint = Endpoint.PORT_STATUS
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
    endpoint = Endpoint.FIRMWARE
    data = _read(endpoint, text)
    if not any(key.startswith("webs_state_") for key in data):
        raise ParseFailed(endpoint.value)
    return data


def parse_devicemap(text: str) -> dict[str, Any]:
    """``ajax_status.xml``: the devicemap groups (``wan``, ``wan0``, ``sys``, ...), as the library reads them."""
    endpoint = Endpoint.DEVICEMAP
    data = _read(endpoint, text)
    if not data:
        raise ParseFailed(endpoint.value)
    return data


def parse_hook(text: str) -> dict[str, Any]:
    """``appGet.cgi``: one key per hook call or nvram key. An empty object is an empty answer, not a failure."""
    endpoint = Endpoint.HOOK
    data = _read(endpoint, text)
    if not data and not _EMPTY_OBJECT.match(text.lstrip("﻿")):
        raise ParseFailed(endpoint.value)
    return data
