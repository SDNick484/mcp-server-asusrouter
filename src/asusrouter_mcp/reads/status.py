"""``asusrouter_get_status``: call first. Router model, firmware, uptime, CPU and RAM use, WAN up or down, how many
AiMesh nodes are in each state, client counts, and warnings. Reads the groups ``status``, ``topology`` (node
states), and ``firmware`` (update availability).

Where the router does not say, the answer is ``None`` (or the warning is left out): nothing here is guessed.

The not-configured answer is a normal result, not a tool error: ``status`` is ``not_configured``, ``problems`` names
the missing ``ASUSROUTER_*`` variables (never their values), and ``hint`` says what to set. CI's smoke tests rely on
it (``scripts/smoke_stdio.py`` fails on an error result, and ``deploy/alpine/smoke-test.sh`` checks ``status``,
``problems``, and ``hint``). A configured server answers ``status: "ok"`` whenever it could read the router, even
from stale data (``stale`` and the ``data_stale`` warning say so); a read it cannot make at all is a tool error.

The payload is one TypedDict, so the not-configured answer (which has none of the router's data) fits the same
output schema: every field beyond the envelope, ``status``, and ``problems`` is ``NotRequired``, and a configured
answer always carries all of them.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Literal, NotRequired, cast

from mcp.server import MCPServer
from typing_extensions import TypedDict

from ..cache import Freshness, combine
from ..config import Config
from ..context import AppContext, router_problems
from ..data import RouterData
from ..derive import Band, NodeState, band_from_connection_key, node_state
from ..remote import tier
from ..tools import READ_ONLY
from .common import Envelope, envelope, run_read
from .wan import internet_up

WarningCode = Literal["stale_node", "node_offline", "firmware_update", "wan_down", "insecure_http", "data_stale"]

_BANDS: tuple[Band, ...] = ("2.4GHz", "5GHz", "6GHz")
_UPTIME = re.compile(r"\((\d+)\s+secs since boot\)")


class StatusWarning(TypedDict):
    code: WarningCode
    message: str


class ClientCounts(TypedDict):
    online: int  # distinct clients attached anywhere (AiMesh nodes themselves are not clients)
    wired: int
    wireless: dict[Band, int]


class StatusPayload(Envelope):
    status: Literal["ok", "not_configured"]
    problems: list[str]  # names of the missing or malformed ASUSROUTER_* variables, never their values
    hint: NotRequired[str]
    model: NotRequired[str | None]
    firmware: NotRequired[str | None]
    uptime_seconds: NotRequired[int | None]
    cpu_percent: NotRequired[float | None]  # share of CPU time used since boot, not the current load
    ram_percent: NotRequired[float | None]
    wan_up: NotRequired[bool | None]
    nodes: NotRequired[dict[NodeState, int]]  # AiMesh nodes (not the router) by state
    clients: NotRequired[ClientCounts]
    warnings: NotRequired[list[StatusWarning]]
    capabilities: NotRequired[list[str]]
    limitations: NotRequired[list[str]]


# --- small readers: the router sends strings, and sometimes nothing -----------------------------------------------


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _number(value: Any) -> int | None:
    try:
        return int(_text(value))
    except ValueError:
        return None


def _mac(value: Any) -> str:
    return _text(value).upper()


def _percent(used: int, total: int) -> float:
    return round(100.0 * used / total, 1)


def _section(data: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = data.get(key)
    return value if isinstance(value, Mapping) else {}


# --- what the status sources say -----------------------------------------------------------------------------------


def _firmware_version(identity: Mapping[str, Any], router: Mapping[str, Any] | None) -> str | None:
    """The router's firmware, as ``firmver.buildno_extendno`` (which is how the onboarding list writes ``fwver``),
    or that list's own ``fwver`` for the router when an identity key is missing."""
    parts = [_text(identity.get(key)) for key in ("firmver", "buildno", "extendno")]
    if all(parts):
        return f"{parts[0]}.{parts[1]}_{parts[2]}"
    return _text(router.get("fwver")) or None if router else None


def _model(identity: Mapping[str, Any], router: Mapping[str, Any] | None) -> str | None:
    named = _text(router.get("ui_model_name")) if router else ""
    return named or _text(identity.get("odmpid")) or _text(identity.get("productid")) or None


def _uptime_seconds(devicemap: Mapping[str, Any]) -> int | None:
    found = _UPTIME.search(_text(_section(devicemap, "sys").get("uptimeStr")))
    return int(found.group(1)) if found else None


def _cpu_percent(hook_main: Mapping[str, Any]) -> float | None:
    """Used over total across every core, from the router's running totals (``cpu{n}_usage``, ``cpu{n}_total``).

    The totals count since boot (they track the uptime in clock ticks), so this is an average since boot. The
    router gives one reading and the library's current-load figure needs two, so the current load is not claimed.
    """
    usage = _section(hook_main, "cpu_usage")
    used = total = 0
    core = 1
    while f"cpu{core}_total" in usage:
        core_used, core_total = _number(usage.get(f"cpu{core}_usage")), _number(usage.get(f"cpu{core}_total"))
        if core_used is None or core_total is None:
            return None
        used, total = used + core_used, total + core_total
        core += 1
    return _percent(used, total) if total > 0 else None


def _ram_percent(hook_main: Mapping[str, Any]) -> float | None:
    memory = _section(hook_main, "memory_usage")
    total, used, free = (_number(memory.get(key)) for key in ("mem_total", "mem_used", "mem_free"))
    if used is None and total is not None and free is not None:
        used = total - free
    return _percent(used, total) if total and used is not None else None


def _wan_up(hook_wan: Mapping[str, Any], devicemap: Mapping[str, Any]) -> bool | None:
    """Whether the internet is up, by the one rule the WAN tool uses (``reads.wan.internet_up``), so the two cannot
    disagree: ``link_internet`` says so and the unit in use is not known to be down; ``None`` when nothing is reported.

    ASSUMPTION AR-009: ``link_internet`` equal to 2 is the internet reachable. ASSUMPTION AR-017: the unit's own
    state, stop reason, and physical link can overrule a stale ``link_internet``.
    """
    return internet_up(hook_wan, devicemap)


# --- nodes ---------------------------------------------------------------------------------------------------------


def _split_router(
    nodes: list[dict[str, Any]], identity: Mapping[str, Any]
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """The router and the AiMesh nodes from the onboarding list. The router is the entry with the router's own LAN
    MAC (from the identity keys); failing that, the first entry, because the list is router first.
    ASSUMPTION AR-008."""
    own = {_mac(identity.get("lan_hwaddr")), _mac(identity.get("label_mac"))} - {""}
    for index, node in enumerate(nodes):
        if _mac(node.get("mac")) in own:
            return node, nodes[:index] + nodes[index + 1 :]
    return (nodes[0], nodes[1:]) if nodes else (None, [])


def _attached(onboarding: Mapping[str, Any], mac: str) -> int:
    """Distinct clients the router lists under the node ``mac``, over any connection."""
    under = onboarding.get("attached", {}).get(mac, {})
    return len({m for macs in under.values() for m in macs if m != mac})


def _describe(node: Mapping[str, Any]) -> str:
    mac = _mac(node.get("mac"))
    alias = _text(node.get("alias"))
    return f"node {alias} ({mac})" if alias and alias.upper() != mac else f"node {mac}"


def _client_counts(onboarding: Mapping[str, Any]) -> ClientCounts:
    """Distinct clients by how they connect, from the router's per-node attachment lists.

    The nodes themselves are listed there as wired clients of the router and are left out. A client listed both as
    wired and over a radio counts once, as wireless (the router's wired lists are seen at its ports and can also hold
    a client that is really behind a node). A connection key that is neither wired nor a known band is not counted.
    """
    node_macs = {_mac(node.get("mac")) for node in onboarding.get("nodes", [])}
    wireless: dict[str, Band] = {}
    wired: set[str] = set()
    for connections in onboarding.get("attached", {}).values():
        for key, macs in connections.items():
            band = band_from_connection_key(key)
            for mac in macs:
                if mac in node_macs:
                    continue
                if band is not None:
                    wireless.setdefault(mac, band)
                elif key.startswith("wired"):
                    wired.add(mac)
    wired -= wireless.keys()
    per_band: dict[Band, int] = dict.fromkeys(_BANDS, 0)
    for band in wireless.values():
        per_band[band] += 1
    return {"online": len(wired) + len(wireless), "wired": len(wired), "wireless": per_band}


# --- the payload ---------------------------------------------------------------------------------------------------


def _node_warnings(
    nodes: list[dict[str, Any]], topology: Mapping[str, Any], counts: dict[NodeState, int]
) -> list[StatusWarning]:
    ports = topology["port_status"]
    stale: list[StatusWarning] = []
    offline: list[StatusWarning] = []
    for node in nodes:
        mac = _mac(node.get("mac"))
        state, evidence = node_state(node, ports.get(mac), _attached(topology["onboarding"], mac))
        counts[state] += 1
        if state == "stale":
            stale.append(
                {
                    "code": "stale_node",
                    "message": f"The router reports {_describe(node)} offline, but it shows signs of life "
                    f"({', '.join(evidence)}). Its management services may be stuck.",
                }
            )
        elif state == "offline":
            offline.append(
                {
                    "code": "node_offline",
                    "message": f"The router reports {_describe(node)} offline, and nothing shows it is alive.",
                }
            )
    return stale + offline


def _firmware_warnings(
    router: dict[str, Any] | None, nodes: list[dict[str, Any]], firmware: Mapping[str, Any]
) -> list[StatusWarning]:
    """An update is available for the router or a node: its ``newfwver`` names a version. The router's own
    ``webs_state_flag`` (not ``0``) counts too. ASSUMPTION AR-010: a non-zero ``webs_state_flag`` means an
    update is on offer. ASSUMPTION AR-007: ``newfwver`` and the router's check agree on whether one exists."""
    out: list[StatusWarning] = []
    flag = _text(firmware.get("webs_state_flag"))
    if router is not None and not _text(router.get("newfwver")) and flag not in ("", "0"):
        out.append({"code": "firmware_update", "message": "The router reports a firmware update for the router."})
    for who, node in [("the router", router), *[(_describe(n), n) for n in nodes]]:
        if node is None:
            continue
        newer = _text(node.get("newfwver"))
        if newer:
            current = _text(node.get("fwver"))
            out.append(
                {
                    "code": "firmware_update",
                    "message": f"A firmware update is available for {who}: {current or 'unknown'} to {newer}.",
                }
            )
    return out


def _capabilities(config: Config) -> tuple[list[str], list[str]]:
    caps = ["clients", "topology", "wan", "wifi", "firmware"]
    limits = [
        "read-only: nothing here changes the router",
        "cpu_percent is the share of CPU time used since the router booted (the router reports running totals), "
        "not the current load",
        "clients behind an unmanaged switch are credited to the router, which is where the router sees them",
        "AiMesh nodes are not counted as clients, and a client the router lists as both wired and wireless is "
        "counted once, as wireless",
        "a node is stale when the router reports it offline yet it shows signs of life; whether that matches "
        "the real fault is not yet checked on hardware",
    ]
    if config.show_wan_addresses:
        caps.append("wan_addresses")
    else:
        limits.append("WAN addresses are hidden (set ASUSROUTER_SHOW_WAN_ADDRESSES=true to show them)")
    return caps, limits


def not_configured(config: Config) -> StatusPayload:
    """The normal-result answer when the router settings are missing: the variable names, never their values."""
    problems = router_problems(config) or ["ASUSROUTER_HOST"]
    return cast(
        StatusPayload,
        {
            **envelope(config, Freshness(False, 0.0, None)),
            "status": "not_configured",
            "problems": problems,
            "hint": "Set these environment variables: " + ", ".join(problems),
        },
    )


async def build_status(data: RouterData, config: Config) -> StatusPayload:
    """The status answer for a configured server (reads the ``status``, ``topology``, and ``firmware`` groups)."""
    main, fresh_main = await data.fetch("status")
    topology, fresh_topology = await data.fetch("topology")
    firmware, fresh_firmware = await data.fetch("firmware")
    fresh = combine([fresh_main, fresh_topology, fresh_firmware])

    identity = main["hook_identity"]
    router, _ = _split_router(main["onboarding"]["nodes"], identity)
    _, topology_nodes = _split_router(topology["onboarding"]["nodes"], identity)
    firmware_router, firmware_nodes = _split_router(firmware["onboarding"]["nodes"], identity)
    caps, limits = _capabilities(config)

    counts: dict[NodeState, int] = {"online": 0, "stale": 0, "offline": 0}
    wan_up = _wan_up(main["hook_wan"], main["devicemap"])
    warnings: list[StatusWarning] = []
    if wan_up is False:
        warnings.append({"code": "wan_down", "message": "The router reports the WAN as down."})
    warnings += _node_warnings(topology_nodes, topology, counts)
    warnings += _firmware_warnings(firmware_router, firmware_nodes, firmware["firmware"])
    if config.allow_insecure_http:
        warnings.append(
            {
                "code": "insecure_http",
                "message": "The router is read over plain HTTP: credentials and data cross the network unprotected.",
            }
        )
    if fresh.stale:
        reason = f" ({fresh.stale_reason})" if fresh.stale_reason else ""
        warnings.append(
            {
                "code": "data_stale",
                "message": f"The router could not be read just now{reason}; this is the last answer, "
                f"{round(fresh.age_seconds)} seconds old.",
            }
        )

    return cast(
        StatusPayload,
        {
            **envelope(config, fresh),
            "status": "ok",
            "problems": [],
            "model": _model(identity, router),
            "firmware": _firmware_version(identity, router),
            "uptime_seconds": _uptime_seconds(main["devicemap"]),
            "cpu_percent": _cpu_percent(main["hook_main"]),
            "ram_percent": _ram_percent(main["hook_main"]),
            "wan_up": wan_up,
            "nodes": counts,
            "clients": _client_counts(main["onboarding"]),
            "warnings": warnings,
            "capabilities": caps,
            "limitations": limits,
        },
    )


def register(mcp: MCPServer, ctx: AppContext) -> None:
    config = ctx.config

    @mcp.tool(name="asusrouter_get_status", title="Get router status", annotations=READ_ONLY)
    @tier("read")
    async def asusrouter_get_status() -> StatusPayload:
        """Router status. Call this first.

        <use_case>
        Check the server is configured and get the router model, firmware, uptime, CPU and RAM use, WAN state,
        how many AiMesh nodes are online, stale, or offline, client counts (wired, and wireless by band), and
        warnings (a stuck node, a node offline, a firmware update, WAN down, insecure HTTP, stale data).
        Then use the other tools for detail.
        </use_case>

        <important_notes>
        - Read-only.
        - When variables are missing, `status` is `not_configured`, `problems` names them, and nothing else is
          returned. Otherwise `status` is `ok`.
        - `stale` is true when the router could not be read and this is its last answer; `warnings` says so.
        - `cpu_percent` is an average since boot, not the current load; `limitations` lists what else to keep in
          mind.
        </important_notes>
        """
        if ctx.data is None:
            return not_configured(config)
        return await run_read(ctx, lambda data: build_status(data, config))
