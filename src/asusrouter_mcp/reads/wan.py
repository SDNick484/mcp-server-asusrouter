"""``asusrouter_get_wan``: WAN link and internet state, connection type, unit, and uptime; addresses only with
``ASUSROUTER_SHOW_WAN_ADDRESSES=true``. Group ``wan`` (sources ``hook_wan`` and ``devicemap``).

What the router reports is read as it is, and what it does not report is ``None``, never a guess: a missing key, a
value this module does not know, or an unknown WAN unit all give ``None`` for the fields that depend on them.

The meaning of the router's WAN state values (``link_internet`` 2 means the internet check passes, ``link_wan`` 1
means the WAN port has a link, ``get_wan_unit`` is the unit in use) is the asusrouter library's reading of them and
was observed once, on one router with one unit in use (ASSUMPTION AR-009). The hardware pass confirms the rest,
including what a down WAN looks like.

The unit in use also reports its own state (``wan{n}_state_t``), stop reason (``wan{n}_sbstate_t``), and auxiliary
state (``wan{n}_auxstate_t``). ``link_internet`` can be stale, so ``internet_up`` (and the status tool's ``wan_up``,
through :func:`internet_up`) also asks the unit. The names and that rule are the library's reading; only state 2,
stop reason 0, and auxiliary state 0 were captured (ASSUMPTION AR-017).
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping
from typing import Any, Literal, NamedTuple, NotRequired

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
WanState = Literal[
    "initializing", "connecting", "connected", "disconnected", "stopped", "disabled", "stopping", "unknown"
]
StopReason = Literal[
    "none",
    "ppp_no_response",
    "ppp_authentication_failed",
    "dhcp_deconfigured",
    "invalid_ip_address",
    "manual",
    "system_error",
    "ip_and_gateway_conflict",
    "meter_limit",
    "pin_code_error",
    "ppp_lack_of_activity",
    "data_limit",
    "usb_scan",
    "unknown",
]

# ASSUMPTION AR-017: the asusrouter library's tables (asusrouter.modules.common.wan, 2.0.2) for wan{n}_state_t and
# wan{n}_sbstate_t. A number outside a table is "unknown", never a guess.
_STATES: Mapping[int, WanState] = {
    0: "initializing",
    1: "connecting",
    2: "connected",
    3: "disconnected",
    4: "stopped",
    5: "disabled",
    6: "stopping",
}
_STOP_REASONS: Mapping[int, StopReason] = {
    0: "none",
    1: "ppp_no_response",
    2: "ppp_authentication_failed",
    3: "dhcp_deconfigured",
    4: "invalid_ip_address",
    5: "manual",
    6: "system_error",
    7: "ip_and_gateway_conflict",
    8: "meter_limit",
    9: "pin_code_error",
    10: "ppp_lack_of_activity",
    11: "data_limit",
    12: "usb_scan",
}
# wan{n}_auxstate_t: 0 none, 1 no physical link, 2 no internet activity.
_AUX_NO_PHYSICAL_LINK = 1
_AUX_KNOWN = frozenset({0, 1, 2})
_LINK_WAN_KEY = {0: "link_wan", 1: "link_wan1"}
_UPTIME = re.compile(r"\((\d+) secs since boot\)")


class WanPayload(Envelope):
    link_up: bool | None  # the WAN port of the unit in use has a link; None when not reported
    internet_up: bool | None  # the internet check passes and the unit in use is not known to be down
    connection_type: ConnectionType | None  # dhcp, static, pppoe, pptp, or unknown; None when not reported
    wan_unit: int | None  # 0 or 1: the WAN unit in use; None when the router does not say
    state: WanState | None  # the unit in use: initializing, connecting, connected, ...; None when not reported
    stop_reason: StopReason | None  # why the unit is not connected, in the router's terms; none when it is
    no_physical_link: bool | None  # the unit reports no physical link (the cable); None when not reported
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


class UnitState(NamedTuple):
    """What the unit in use says about itself. A field is ``None`` when the unit is not known or the key is absent."""

    state: WanState | None
    stop_reason: StopReason | None
    no_physical_link: bool | None


def _named[T: str](hook: Mapping[str, Any], key: str, table: Mapping[int, T]) -> T | Literal["unknown"] | None:
    """The table's name for the number in ``hook[key]``; ``None`` when the key is absent or empty, ``"unknown"`` for
    anything the table does not hold."""
    if not _text(hook.get(key)):
        return None
    number = _int(hook.get(key))
    return table.get(number, "unknown") if number is not None else "unknown"


def unit_state(hook: Mapping[str, Any], unit: int | None) -> UnitState:
    """The state, stop reason, and physical link of ``unit`` from ``hook_wan`` (ASSUMPTION AR-017).

    An absent or empty key is ``None``; a value outside the library's table is ``"unknown"`` (``None`` for the
    boolean, which has no unknown member).
    """
    if unit is None:
        return UnitState(None, None, None)
    aux = _int(hook.get(f"wan{unit}_auxstate_t"))
    return UnitState(
        _named(hook, f"wan{unit}_state_t", _STATES),
        _named(hook, f"wan{unit}_sbstate_t", _STOP_REASONS),
        aux == _AUX_NO_PHYSICAL_LINK if aux in _AUX_KNOWN else None,
    )


def internet_up(hook: Mapping[str, Any], devicemap: Mapping[str, Any]) -> bool | None:
    """Whether the internet is up: ``link_internet`` says so and the unit in use is not known to be down.

    This is the one rule the WAN tool and the status tool share, so they cannot disagree. The router's
    ``link_internet`` can be stale, so the unit's own state (the library's rule, which cites the firmware web UI) must
    also not say otherwise: a unit that is not connected, has a stop reason, or reports no physical link is down.
    A value the tables do not name, or a key the router does not send, says nothing, and ``link_internet`` stands.
    A unit that does not report its state says nothing, whatever its other keys hold. ``None`` only when neither the
    flag nor the unit says anything. ASSUMPTION AR-009 and AR-017.
    """
    wan_group = devicemap.get("wan")
    fallback = wan_group.get("link_internet") if isinstance(wan_group, Mapping) else None
    flag = _int(hook.get("link_internet"))
    if flag is None:
        flag = _int(fallback)
    unit = unit_state(hook, _unit(hook, devicemap))
    if unit.state is not None and (
        unit.state not in ("connected", "unknown")
        or unit.stop_reason not in (None, "none", "unknown")
        or unit.no_physical_link is True
    ):
        return False  # the unit reports its state, and it says down (without a state, the unit says nothing)
    return None if flag is None else flag == 2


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

    unit_says = unit_state(hook, unit)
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
        "internet_up": internet_up(hook, devicemap),
        "connection_type": connection_type,
        "wan_unit": unit,
        "state": unit_says.state,
        "stop_reason": unit_says.stop_reason,
        "no_physical_link": unit_says.no_physical_link,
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
        """WAN state: link, internet, why it is down, connection type, unit in use, and uptime.

        <use_case>
        Check whether the router's WAN is up and how it connects (DHCP, static, PPPoE, PPTP), after a
        get_status warning or when the internet seems down.
        </use_case>

        <important_notes>
        - Read-only. `link_up` is the WAN port. `internet_up` is the router's own internet check, and it is
          false when the unit in use says it is down even if that check still says up.
        - `state` (connected, disconnected, connecting, and so on), `stop_reason`, and `no_physical_link` are the
          unit in use's own report. When the WAN is down, quote `stop_reason` (for example
          `ppp_authentication_failed` or `dhcp_deconfigured`) and say if `no_physical_link` is true: they are the
          router's own words for why. A value the server does not know is `unknown`, and these are null when the
          router does not report them.
        - A field the router does not report is null, never a guess. `uptime_seconds` is the router's time
          since boot, not how long the WAN has been connected.
        - `ip`, `gateway`, and `dns` appear only when the server has ASUSROUTER_SHOW_WAN_ADDRESSES=true;
          otherwise `address_present` says whether an address is held.
        - `stale` is true when the router could not be reached and this is the last answer.
        </important_notes>
        """
        return await run_read(ctx, lambda data: build_wan(data, ctx.config))
