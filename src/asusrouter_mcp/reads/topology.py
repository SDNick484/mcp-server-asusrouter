"""``asusrouter_get_topology``: per AiMesh node, its state (online, stale, offline) with the evidence,
backhaul, ports, and client counts. Group ``topology``.

Sources: the ``clients`` group (the client counts), ``onboarding`` (the node records), ``port_status`` (each
node's ports), and ``hook_identity`` (the router's own LAN MAC). The last one is what tells the router from the
nodes: in the stale capture the router and the node both report ``level`` 0 and ``re_path`` 0.

State and backhaul come from ``derive.py``; nothing is worked out here that the router does not report. A value the
router leaves blank is ``None`` in the payload, never a guess.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Literal

from mcp.server import MCPServer
from typing_extensions import TypedDict

from ..cache import Freshness, combine
from ..config import Config
from ..context import AppContext
from ..data import RouterData
from ..derive import (
    Backhaul,
    Band,
    NodeState,
    PlacedClient,
    attached_under,
    backhaul_details,
    count_clients,
    decode_backhaul,
    node_state,
    place_clients,
)
from ..errors import ParseFailed
from ..remote import tier
from ..tools import READ_ONLY
from .common import Envelope, envelope, run_read


class PortRow(TypedDict):
    port: str  # the router's port id: W0 (WAN), L1 to L8 (LAN), U1 (USB)
    label: str | None  # the router's display label ("2.5G LAN3"); None when it is blank (a stale node's are)
    up: bool  # link up
    link_rate_mbps: int | None  # None when the router gives no number


class ClientCounts(TypedDict):
    """Online clients on the node, as ``asusrouter_list_clients`` places them: ``wired``, ``wireless`` by band, and the
    ``total``, which also has any client whose band the router does not report."""

    wired: int
    wireless: dict[Band, int]
    total: int


class NodeRow(TypedDict):
    mac: str
    label: str | None  # the router's alias for the node; None when it has none
    model: str | None
    firmware: str | None
    role: Literal["router", "node"]
    router_reports_online: bool
    state: NodeState
    state_evidence: list[str]
    backhaul: Backhaul | None  # None for the router, which has no backhaul
    re_path: str | None  # the raw value the backhaul was read from; None when the router reports none
    backhaul_rssi_dbm: int | None  # the node's uplink signal on a wireless backhaul; None otherwise or when unreported
    backhaul_link_rate_mbps: int | None  # the uplink rate on an ethernet backhaul; None otherwise or when unreported
    backhaul_parent: str | None  # the MAC of the node the backhaul goes to; None when the router names no one
    ports: list[PortRow]
    client_counts: ClientCounts | None  # None when the router's client list could not be parsed


class TopologyPayload(Envelope):
    nodes: list[NodeRow]  # the router first, then the nodes in the router's order
    # Online clients in no row's counts: on a node this list does not name, or with no node reported. With the rows'
    # totals it adds up to ``clients.online`` in the status. None when the client list could not be parsed.
    clients_on_no_listed_node: int | None


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _port_row(port_id: str, fields: Mapping[str, Any]) -> PortRow:
    rate = _text(fields.get("link_rate"))
    return {
        "port": port_id,
        "label": _text(fields.get("ui_display")) or None,
        "up": _text(fields.get("is_on")) == "1",
        "link_rate_mbps": int(rate) if rate.isdigit() else None,
    }


def _client_counts(clients: Iterable[PlacedClient]) -> ClientCounts:
    tally = count_clients(clients)
    return {"wired": tally["wired"], "wireless": tally["wireless"], "total": tally["online"]}


async def _clients(data: RouterData) -> tuple[list[PlacedClient] | None, list[Freshness]]:
    """Every client and where it is, or ``None`` when the router's client list cannot be parsed: the mesh's health does
    not need it, and an unknown count is not 0. A router that cannot be read at all still raises."""
    try:
        clients, fresh = await data.fetch("clients")
    except ParseFailed:
        return None, []
    return place_clients(clients["onboarding"], clients["update_clients"]), [fresh]


def _router_mac(identity: Mapping[str, Any], macs: list[str]) -> str | None:
    """The router's own LAN MAC if it names a listed node, else the first listed, else ``None``.

    ASSUMPTION AR-008: the onboarding list puts the router first. Relied on only when neither MAC names a node.
    """
    for key in ("lan_hwaddr", "label_mac"):
        candidate = _text(identity.get(key)).upper()
        if candidate in macs:
            return candidate
    return macs[0] if macs else None


async def build_topology(data: RouterData, config: Config) -> TopologyPayload:
    clients, fresh_clients = await _clients(data)  # first, so the node list below is no older than the counts
    groups, fresh = await data.fetch("topology")
    onboarding = groups["onboarding"]
    ports_by_node: Mapping[str, Mapping[str, Mapping[str, Any]]] = groups["port_status"]
    records = [r for r in onboarding["nodes"] if _text(r.get("mac"))]
    router = _router_mac(groups.get("hook_identity") or {}, [_text(r["mac"]).upper() for r in records])

    rows: list[NodeRow] = []
    for record in records:
        mac = _text(record["mac"]).upper()
        is_router = mac == router
        ports = ports_by_node.get(mac)
        state, evidence = node_state(record, ports, attached_under(onboarding, mac))
        backhaul, re_path = decode_backhaul(record)
        details = backhaul_details(record, records, backhaul)
        rows.append(
            {
                "mac": mac,
                "label": _text(record.get("alias")) or None,
                "model": _text(record.get("ui_model_name")) or _text(record.get("model_name")) or None,
                "firmware": _text(record.get("fwver")) or None,
                "role": "router" if is_router else "node",
                "router_reports_online": _text(record.get("online")) == "1",
                "state": state,
                "state_evidence": evidence,
                "backhaul": None if is_router else backhaul,
                "re_path": re_path or None,
                "backhaul_rssi_dbm": None if is_router else details["rssi_dbm"],
                "backhaul_link_rate_mbps": None if is_router else details["link_rate_mbps"],
                "backhaul_parent": None if is_router else details["parent_mac"],
                "ports": [_port_row(pid, fields) for pid, fields in (ports or {}).items()],
                "client_counts": None if clients is None else _client_counts(c for c in clients if c.node_mac == mac),
            }
        )
    rows.sort(key=lambda row: row["role"] != "router")  # stable: the router first, the rest as listed
    listed = {row["mac"] for row in rows}
    return {
        **envelope(config, combine([fresh, *fresh_clients])),
        "nodes": rows,
        "clients_on_no_listed_node": None
        if clients is None
        else count_clients(c for c in clients if c.node_mac not in listed)["online"],
    }


def register(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name="asusrouter_get_topology", title="Get AiMesh topology", annotations=READ_ONLY)
    @tier("read")
    async def asusrouter_get_topology() -> TopologyPayload:
        """AiMesh topology: the router and each node, with its state, backhaul, ports, and client counts.

        <use_case>
        Check whether the mesh is healthy and find a node that is not. Use it when `asusrouter_get_status`
        warns of a stale or offline node, or to see which node has how many clients and over what link.
        </use_case>

        <important_notes>
        - Read-only. The router comes first, then the nodes.
        - `state` is `online` (the router reports the node online), `stale` (reported offline, but a port link is
          up or clients are attached under it, so it is likely alive with its management services down), or
          `offline` (reported offline with no sign of life). `state_evidence` lists what was seen
          (`port_link_up`, `clients_attached`, `port_labels_blank`).
        - `backhaul` is `ethernet`, a band (`2.4GHz`, `5GHz`, `6GHz`), `mlo`, or `unknown` (the router does not say,
          says two things, or the node is stale or offline); `re_path` is the raw value it was read from.
        - `backhaul_rssi_dbm` is the node's uplink signal on a wireless backhaul, `backhaul_link_rate_mbps` the
          uplink rate on an ethernet one, and `backhaul_parent` the MAC of the node it connects to. Each is null for
          the router, for the other kind of backhaul, and whenever the router does not report it. They follow the
          upstream library's reading and are not yet confirmed on a router (ASSUMPTION AR-015).
        - `client_counts` are the online clients `asusrouter_list_clients` puts on the node. Their totals, plus
          `clients_on_no_listed_node`, add up to `clients.online` in `asusrouter_get_status`. A client whose band
          the router does not report is in `total` only. All are null when the client list cannot be read.
        - A blank value from the router is null here, never a guess.
        </important_notes>
        """
        return await run_read(ctx, lambda data: build_topology(data, ctx.config))
