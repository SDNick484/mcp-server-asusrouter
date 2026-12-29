"""``asusrouter_reboot``: restart the router, or one AiMesh node (spec section 11). Needs both write flags.

One target per call: the word ``router``, or one node by its MAC as the topology lists it. There is no "all nodes", and
none can be made: the library notes that the node request without a device list restarts the router and every node
(asusrouter 2.0.3, ``modules.common.command`` line 29), so the template takes exactly one MAC and is not sent without.

Manual only. Nothing here schedules, repeats, or starts a restart because of what a read found.

A restart cannot be read back as a setting, and this tool never says it happened. The router's own uptime would show
it, but not in time: the library gives a restarted router 30 seconds before it first asks and up to 300 to return
(asusrouter 2.0.3, ``asusrouter.asusrouter`` lines 94 to 97), and a tool call may wait 30 seconds at most. Asking a
router that is going down would only put this server's client into its back-off. For a node the router reports no uptime
at all. So there is no read-back, the answer is always ``unconfirmed``, and the effect says where to look afterwards.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from typing import Annotated, Any, Final, Literal, NamedTuple

from mcp.server import MCPServer
from pydantic import Field

from ..context import AppContext
from ..derive import attached_under, backhaul_details, decode_backhaul, name_and_source, node_state, place_clients
from ..errors import WriteRefused
from ..remote import tier
from ..tools import DESTRUCTIVE
from ..writes import Change, ConfirmToken, FreshReader, Plan, WriteAction, WritePayload, run_write

TOOL: Final = "asusrouter_reboot"
ROUTER_TARGET: Final = "router"
_MAC: Final = r"([0-9A-F]{2}:){5}[0-9A-F]{2}"

# ASSUMPTION AR-028: this service restarts the router, and only the router.
ROUTER = WriteAction(name="reboot.router", service="reboot", disruptive=True, read_back=())
# ASSUMPTION AR-029: this mode with one MAC in its device list restarts that node, and nothing else.
NODE = WriteAction(
    name="reboot.node",
    service=None,
    mode="device_reboot",
    params={"device_list": _MAC},
    disruptive=True,
    read_back=(),
)
ACTIONS = (ROUTER, NODE)

# ASSUMPTION AR-029: the node record's capability 2, bit 0, says that the node can be restarted on request.
_CAPABILITY, _CAPABILITY_BIT = "2", 1


class _Mesh(NamedTuple):
    onboarding: Mapping[str, Any]
    nodes: Mapping[str, Mapping[str, Any]]  # MAC -> its record, the router's included
    routers: tuple[str, ...]  # the listed MACs that are the router's own (nearly always one)

    def label(self, mac: str) -> str:
        alias = _text(self.nodes[mac].get("alias"))
        return f"{alias} ({mac})" if alias and alias.upper() != mac else mac

    def others(self, *without: str) -> list[str]:
        return [mac for mac in self.nodes if mac not in self.routers and mac not in without]


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _normalise(target: str) -> str:
    """``router``, or a MAC as the router writes it. Anything else is returned as it is, and refused by the plan."""
    text = target.strip()
    return ROUTER_TARGET if text.casefold() == ROUTER_TARGET else text.upper().replace("-", ":")


async def _read_mesh(fresh: FreshReader) -> _Mesh:
    """The AiMesh list, and which of it is the router. Refuses when the router's own MACs name nothing in the list: the
    read tools then take the first one for the router, which is not enough to restart something by."""
    onboarding = await fresh.source("onboarding")
    identity = await fresh.source("hook_identity")
    nodes = {mac: record for record in onboarding["nodes"] if (mac := _text(record.get("mac")).upper())}
    own = [_text(identity.get(key)).upper() for key in ("lan_hwaddr", "label_mac")]
    routers = tuple(dict.fromkeys(mac for mac in own if mac in nodes))
    if not routers:
        raise WriteRefused(
            "The router's AiMesh list does not show which entry is the router itself, so it is not known what a "
            "restart would take down. Nothing was changed."
        )
    return _Mesh(onboarding, nodes, routers)


def _can_restart(record: Mapping[str, Any]) -> bool:
    capability = record.get("capability")
    value = _text(capability.get(_CAPABILITY)) if isinstance(capability, Mapping) else ""
    return value.isdecimal() and bool(int(value) & _CAPABILITY_BIT)


def _uplink(mesh: _Mesh, mac: str, target: str) -> Literal["target", "elsewhere", "unknown"]:
    """Whether the node ``mac`` reaches the router through ``target``, following the parents the router reports."""
    records = list(mesh.nodes.values())
    seen: set[str] = set()
    while mac not in seen:
        seen.add(mac)
        record = mesh.nodes[mac]
        parent = backhaul_details(record, records, decode_backhaul(record)[0])["parent_mac"]
        if parent is None:
            return "unknown"
        if parent == target:
            return "target"
        if parent in mesh.routers:
            return "elsewhere"
        mac = parent
    return "unknown"


async def _clients_on(fresh: FreshReader, mesh: _Mesh, *groups: Collection[str]) -> list[list[str]]:
    """For each group of node MACs, the clients on them, by name and MAC. One the router lists under a node without a
    record of it is included: it does not say that the client is offline."""
    clients = place_clients(mesh.onboarding, await fresh.source("update_clients"))
    return [
        sorted(
            f"{name_and_source(c.record or {}, c.mac)[0]} ({c.mac})"
            for c in clients
            if c.online is not False and c.node_mac in macs
        )
        for macs in groups
    ]


def _names(mesh: _Mesh, macs: Sequence[str]) -> str:
    return ", ".join(mesh.label(mac) for mac in macs)


def _plan_router(mesh: _Mesh) -> Plan:
    nodes = mesh.others()
    behind = f" The AiMesh nodes lose their uplink meanwhile: {_names(mesh, nodes)}." if nodes else ""
    return Plan(
        {"target": f"the router ({mesh.routers[0]})", "nodes": [mesh.label(mac) for mac in nodes]},
        ROUTER,
        {},
        [Change("router", "running", "restarting")],
        "The router restarts. Every client loses the network, and the internet connection goes down, until it is back. "
        f"How long that takes is not known.{behind} This server cannot reach the router either until then. Afterwards, "
        "an uptime_seconds in asusrouter_get_status (with stale false) shorter than the time since the request shows "
        "that it restarted.",
    )


async def _plan_node(fresh: FreshReader, mesh: _Mesh, target: str) -> Plan:
    if target in mesh.routers:
        raise WriteRefused(
            f"That MAC is the router's own, not a node's. To restart the router, use target \"{ROUTER_TARGET}\". "
            "Nothing was changed."
        )
    record = mesh.nodes.get(target)
    if record is None:
        raise WriteRefused(
            "The router lists no AiMesh node with that MAC. asusrouter_get_topology has the nodes' MACs. Nothing was "
            "changed."
        )
    if not _can_restart(record):
        raise WriteRefused(
            "The router does not report that this node can be restarted on request, and what it would do with such a "
            "request is not known. Nothing was changed."
        )
    ports = (await fresh.source("port_status")).get(target)
    state, _ = node_state(record, ports, attached_under(mesh.onboarding, target))
    uplinks = {mac: _uplink(mesh, mac, target) for mac in mesh.others(target)}
    downstream = [mac for mac, uplink in uplinks.items() if uplink == "target"]
    unknown = [mac for mac, uplink in uplinks.items() if uplink == "unknown"]
    clients, downstream_clients = await _clients_on(fresh, mesh, {target}, downstream)

    label = mesh.label(target)
    count = f"{len(clients)} client{'' if len(clients) == 1 else 's'}"
    if state == "online":
        effect = [f"{label} restarts, which drops the {count} the router lists on it (clients)."]
    else:
        # ASSUMPTION AR-030: open, so neither a yes nor a no is given here.
        effect = [
            f"The router reports {label} as not online ({state}). It is not known whether a restart request reaches a "
            f"node in that state, so this may do nothing. If it does restart, that drops the {count} the router lists "
            "on it (clients)."
        ]
    effect.append("How long the node is gone is not known.")
    if downstream:
        effect.append(f"These nodes connect through it and drop too, with their clients: {_names(mesh, downstream)}.")
    if unknown:
        effect.append(f"It is not known whether these nodes connect through it: {_names(mesh, unknown)}.")
    if not downstream and not unknown:
        effect.append("No other node connects through it, as far as the router reports.")
    effect.append(
        "A wired device behind it that the router lists elsewhere can drop without being named. The router reports no "
        "uptime for a node, so afterwards asusrouter_get_topology shows whether it is online, not that it restarted."
    )
    return Plan(
        {
            "target": label,
            "state": state,
            "clients": clients,
            "downstream_nodes": [mesh.label(mac) for mac in downstream],
            "downstream_clients": downstream_clients,
            "nodes_with_unknown_uplink": [mesh.label(mac) for mac in unknown],
        },
        NODE,
        {"device_list": target},
        [Change("node", state, "restarting")],
        " ".join(effect),
    )


async def plan_reboot(fresh: FreshReader, target: str) -> Plan:
    """``target`` as ``_normalise`` returns it. Always has something to do: no state means "already restarted"."""
    if target != ROUTER_TARGET and not re.fullmatch(_MAC, target):
        raise WriteRefused(
            f'The target is "{ROUTER_TARGET}", or the MAC of one AiMesh node as asusrouter_get_topology lists it. '
            "Several at once are not possible. Nothing was changed."
        )
    mesh = await _read_mesh(fresh)
    return _plan_router(mesh) if target == ROUTER_TARGET else await _plan_node(fresh, mesh, target)


def register(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name=TOOL, title="Reboot the router or one node", annotations=DESTRUCTIVE)
    @tier("power-off")
    async def asusrouter_reboot(
        target: Annotated[
            str,
            Field(description='"router", or the MAC of one AiMesh node as asusrouter_get_topology lists it.'),
        ],
        confirm_token: ConfirmToken = None,
    ) -> WritePayload:
        """Restart the router, or one AiMesh node. Devices lose their connection while it is down.

        <use_case>
        Only when the person asked for this restart. Never on your own initiative because a read looks wrong: say what
        you saw, and let them decide.
        </use_case>

        <important_notes>
        - Show the person the whole preview, above all what drops, and confirm only after they agree.
        - Restarting the router takes every client and the internet connection down. How long is not known.
        - One target per call. There is no way to restart all nodes at once.
        - Whether a restart reaches a node that is `stale` or `offline` is not known. Do not promise that it helps.
        - The answer to a confirmed call is `unconfirmed`, never `applied`: a restart cannot be read back within the
          call. Do not send it again. Check in a few minutes: for the router, `uptime_seconds` in
          `asusrouter_get_status` (with `stale` false); for a node, its `state` in `asusrouter_get_topology`.
        </important_notes>
        """
        wanted = _normalise(target)
        return await run_write(
            ctx,
            tool=TOOL,
            args={"target": wanted},
            plan=lambda fresh: plan_reboot(fresh, wanted),
            confirm_token=confirm_token,
        )
