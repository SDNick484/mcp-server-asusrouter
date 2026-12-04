"""``asusrouter_get_wan``: WAN link and internet state, connection type, unit, and uptime; addresses only with
``ASUSROUTER_SHOW_WAN_ADDRESSES=true``. Group ``wan`` (sources ``hook_wan`` and ``devicemap``).

What the router reports is read as it is, and what it does not report is ``None``, never a guess: a missing key, a
value this module does not know, or an unknown WAN unit all give ``None`` for the fields that depend on them.

The meaning of the router's WAN state values (``link_internet`` 2 means the internet check passes, ``link_wan`` 1
means the WAN port has a link, ``get_wan_unit`` is the unit in use) is the asusrouter library's reading of them and
was observed once, on one router with one unit in use (ASSUMPTION AR-009). The hardware pass confirms the rest,
including what a down WAN looks like.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from typing import Any, Literal, NotRequired

from mcp.server import MCPServer

from ..config import Config
from ..context import AppContext
from ..data import RouterData
from ..remote import tier
from ..tools import READ_ONLY
from .common import Envelope, envelope, run_read

ConnectionType = Literal["dhcp", "static", "pppoe", "pptp", "unknown"]

# The library's IPAddressType values, and its one alias (manual is static). Anything else is "unknown".
_CONNECTION_TYPES: Mapping[str, ConnectionType] = {
    "dhcp": "dhcp",
    "static": "static",
    "manual": "static",
    "pppoe": "pppoe",
    "pptp": "pptp",
}
_LINK_WAN_KEY = {0: "link_wan", 1: "link_wan1"}
_UPTIME = re.compile(r"\((\d+) secs since boot\)")


class WanPayload(Envelope):
    link_up: bool | None  # the WAN port of the unit in use has a link; None when not reported
    internet_up: bool | None  # the router's own internet check passes; None when not reported
    connection_type: ConnectionType | None  # dhcp, static, pppoe, pptp, or unknown; None when not reported
    wan_unit: int | None  # 0 or 1: the WAN unit in use; None when the router does not say
    uptime_seconds: int | None  # the router's time since boot (the router reports no WAN connection time)
    address_present: bool | None  # the unit in use holds an IP address; None when the unit is not known
    ip: NotRequired[str]  # the three below only with ASUSROUTER_SHOW_WAN_ADDRESSES=true, and only when held
    gateway: NotRequired[str]
    dns: NotRequired[list[str]]


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _int(value: Any) -> int | None:
    try:
        return int(_text(value))
    except ValueError:
        return None


def _unit(hook: Mapping[str, Any], devicemap: Mapping[str, Any]) -> int | None:
    """The WAN unit in use: the hook's ``get_wan_unit``, else the devicemap's ``active_wan_unit``."""
    wan_group = devicemap.get("wan")
    fallback = wan_group.get("active_wan_unit") if isinstance(wan_group, Mapping) else None
    for raw in (hook.get("get_wan_unit"), fallback):
        unit = _int(raw)
        if unit in _LINK_WAN_KEY:
            return unit
    return None


# ASSUMPTION AR-009: see _link_up.
def _internet_up(hook: Mapping[str, Any], devicemap: Mapping[str, Any]) -> bool | None:
    wan_group = devicemap.get("wan")
    fallback = wan_group.get("link_internet") if isinstance(wan_group, Mapping) else None
    state = _int(hook.get("link_internet"))
    if state is None:
        state = _int(fallback)
    return None if state is None else state == 2


# ASSUMPTION AR-009: link_wan (link_wan1) equal to 1 is link up; link_internet equal to 2 is internet up.
def _link_up(hook: Mapping[str, Any], unit: int | None) -> bool | None:
    state = _int(hook.get(_LINK_WAN_KEY[unit])) if unit is not None else None
    return None if state is None else state == 1


def _uptime_seconds(devicemap: Mapping[str, Any]) -> int | None:
    sys_group = devicemap.get("sys")
    match = _UPTIME.search(_text(sys_group.get("uptimeStr"))) if isinstance(sys_group, Mapping) else None
    return int(match.group(1)) if match else None


def _address(value: Any) -> str | None:
    """``value`` when it is a usable IP address; not an empty answer, ``0.0.0.0``, or anything else."""
    try:
        address = ipaddress.ip_address(_text(value))
    except ValueError:
        return None
    return None if address.is_unspecified else str(address)


def _addresses(hook: Mapping[str, Any], unit: int) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if ip := _address(hook.get(f"wan{unit}_ipaddr")):
        out["ip"] = ip
    if gateway := _address(hook.get(f"wan{unit}_gateway")):
        out["gateway"] = gateway
    if dns := [a for a in map(_address, _text(hook.get(f"wan{unit}_dns")).split()) if a]:
        out["dns"] = dns
    return out


async def build_wan(data: RouterData, config: Config) -> WanPayload:
    groups, fresh = await data.fetch("wan")
    hook, devicemap = groups["hook_wan"], groups["devicemap"]
    unit = _unit(hook, devicemap)

    connection_type: ConnectionType | None = None
    address_present: bool | None = None
    addresses: dict[str, Any] = {}
    if unit is not None:
        proto = _text(hook.get(f"wan{unit}_proto")).lower()
        if f"wan{unit}_proto" in hook:
            connection_type = _CONNECTION_TYPES.get(proto, "unknown")
        addresses = _addresses(hook, unit)
        address_present = "ip" in addresses

    env = envelope(config, fresh)
    payload: WanPayload = {
        "system": env["system"],
        "generated_at": env["generated_at"],
        "stale": env["stale"],
        "link_up": _link_up(hook, unit),
        "internet_up": _internet_up(hook, devicemap),
        "connection_type": connection_type,
        "wan_unit": unit,
        "uptime_seconds": _uptime_seconds(devicemap),
        "address_present": address_present,
    }
    if "age_seconds" in env:
        payload["age_seconds"] = env["age_seconds"]
    if "stale_reason" in env:
        payload["stale_reason"] = env["stale_reason"]
    if config.show_wan_addresses:
        if "ip" in addresses:
            payload["ip"] = addresses["ip"]
        if "gateway" in addresses:
            payload["gateway"] = addresses["gateway"]
        if "dns" in addresses:
            payload["dns"] = addresses["dns"]
    return payload


def register(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name="asusrouter_get_wan", title="Get WAN state", annotations=READ_ONLY)
    @tier("read")
    async def asusrouter_get_wan() -> WanPayload:
        """WAN state: link, internet, connection type, unit in use, and uptime.

        <use_case>
        Check whether the router's WAN is up and how it connects (DHCP, static, PPPoE, PPTP), after a
        get_status warning or when the internet seems down.
        </use_case>

        <important_notes>
        - Read-only. `link_up` is the WAN port, `internet_up` the router's own internet check.
        - A field the router does not report is null, never a guess. `uptime_seconds` is the router's time
          since boot, not how long the WAN has been connected.
        - `ip`, `gateway`, and `dns` appear only when the server has ASUSROUTER_SHOW_WAN_ADDRESSES=true;
          otherwise `address_present` says whether an address is held.
        - `stale` is true when the router could not be reached and this is the last answer.
        </important_notes>
        """
        return await run_read(ctx, lambda data: build_wan(data, ctx.config))
