"""``asusrouter_list_clients``: who is on the network, where they are attached, and how they are named.
Group ``clients``.

Two sources are joined by MAC. ``update_clients`` (the router's network map) has one record per client it has ever
seen, with names, address, signal, and whether it is online. ``onboarding`` says which AiMesh node each connected
client is attached to and over which connection (``2G_1``, ``5G_2``, ``6G_1``, ``wired_mac``), and carries the node
list that gives each node MAC its label. The record is the authority for names, the guest flag, and whether a client
is online; the attachment is the authority for node and band. The join is ``derive.place_clients``, which the status
and topology counts use too, so the three tools agree on who is online.

Where the router does not say, the field is ``None``: an offline client has no node or band (the router attaches
only connected clients), and a band is read from the connection key, never from the interface or the suffix.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from pydantic import Field
from typing_extensions import TypedDict

from ..config import Config
from ..context import AppContext
from ..data import RouterData
from ..derive import Band, Connection, NameSource, PlacedClient, is_guest, name_and_source, place_clients
from ..remote import tier
from ..tools import READ_ONLY
from .common import Envelope, envelope, run_read

ConnectionFilter = Literal["wired", "wireless", "2.4GHz", "5GHz", "6GHz"]

_CLOCK = re.compile(r"^(\d+):([0-5]\d):([0-5]\d)$")


class ClientRow(TypedDict):
    """One client. ``None`` means the router did not report it, or (node, band, signal, time connected) that the
    client is not connected."""

    mac: str
    ip: str | None
    name: str  # nickname, then DHCP name unless it is the vendor, then vendor, then MAC
    name_source: NameSource
    nickname: str | None
    dhcp_name: str | None  # the router's own name field; it fills it with the vendor when it has nothing better
    vendor: str | None
    device_type: str | None  # the router's device-type icon class, as reported
    online: bool | None  # None: listed under a node, but the router has no record of it to say
    connection: Connection | None
    band: Band | None
    node_mac: str | None  # the router or AiMesh node the client is attached to
    node_label: str | None  # that node's alias; None when the node is not in the AiMesh list
    guest: bool | None  # on a guest network (from isGN); None when the router has no record of the client
    rssi: int | None  # dBm, wireless clients only
    # curRx and curTx as the router reports them, wireless only. ASSUMPTION AR-012: megabits per second, seen from the
    # node (tx_rate is node to client). The payload states no unit.
    rx_rate: float | None
    tx_rate: float | None
    connected_seconds: int | None  # wireless clients only


class ClientsPayload(Envelope):
    count: int
    clients: list[ClientRow]


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _or_none(value: Any) -> str | None:
    return _text(value) or None


def _number(value: Any) -> float | None:
    try:
        return float(_text(value))
    except ValueError:
        return None


def _seconds(value: Any) -> int | None:
    """``HH:MM:SS`` (hours may run past two digits) as seconds; anything else is unknown."""
    match = _CLOCK.match(_text(value))
    if not match:
        return None
    hours, minutes, seconds = (int(part) for part in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def _node_labels(nodes: list[dict[str, Any]]) -> dict[str, str | None]:
    labels: dict[str, str | None] = {}
    for node in nodes:
        mac = _text(node.get("mac")).upper()
        if not mac:
            continue
        config = node.get("config")
        misc = config.get("misc") if isinstance(config, dict) else None
        fallback = misc.get("cfg_alias") if isinstance(misc, dict) else None
        labels[mac] = _or_none(node.get("alias")) or _or_none(fallback)
    return labels


def _row(client: PlacedClient, labels: Mapping[str, str | None]) -> ClientRow:
    rec: Mapping[str, Any] = client.record or {}
    name, name_source = name_and_source(rec, client.mac)
    wireless = client.online and client.connection == "wireless"
    rssi = _number(rec.get("rssi")) if wireless else None
    return {
        "mac": client.mac,
        "ip": _or_none(rec.get("ip")),
        "name": name,
        "name_source": name_source,
        "nickname": _or_none(rec.get("nickName")),
        "dhcp_name": _or_none(rec.get("name")),
        "vendor": _or_none(rec.get("vendor")),
        "device_type": _or_none(rec.get("type")),
        "online": client.online,
        "connection": client.connection,
        "band": client.band,
        "node_mac": client.node_mac,
        "node_label": labels.get(client.node_mac) if client.node_mac else None,
        "guest": is_guest(rec) if client.record else None,
        "rssi": int(rssi) if rssi else None,  # 0 is the router's "no signal", not 0 dBm
        "rx_rate": _number(rec.get("curRx")) if wireless else None,
        "tx_rate": _number(rec.get("curTx")) if wireless else None,
        "connected_seconds": _seconds(rec.get("wlConnectTime")) if wireless else None,
    }


def _sort_key(row: ClientRow) -> tuple[bool, str, str, str]:
    return (row["node_mac"] is None, row["node_mac"] or "", row["name"].casefold(), row["mac"])


def _matches_node(row: ClientRow, node: str) -> bool:
    wanted = node.strip()
    if row["node_mac"] and row["node_mac"] == wanted.upper().replace("-", ":"):
        return True
    return row["node_label"] is not None and row["node_label"].casefold() == wanted.casefold()


def _matches_connection(row: ClientRow, connection: str) -> bool:
    return row["connection"] == connection if connection in ("wired", "wireless") else row["band"] == connection


def _matches_query(row: ClientRow, needle: str) -> bool:
    fields = (row["name"], row["nickname"], row["dhcp_name"], row["vendor"], row["ip"], row["mac"])
    return any(needle in field.casefold() for field in fields if field)


async def build_clients(
    data: RouterData,
    config: Config,
    *,
    node: str | None = None,
    connection: ConnectionFilter | None = None,
    online: bool | None = True,
    query: str | None = None,
) -> ClientsPayload:
    groups, fresh = await data.fetch("clients")
    onboarding, records = groups["onboarding"], groups["update_clients"]
    labels = _node_labels(onboarding["nodes"])
    rows = [_row(client, labels) for client in place_clients(onboarding, records)]
    if online is not None:
        rows = [r for r in rows if r["online"] is online]
    if node and node.strip():
        rows = [r for r in rows if _matches_node(r, node)]
    if connection:
        rows = [r for r in rows if _matches_connection(r, connection)]
    if query and query.strip():
        needle = query.strip().casefold()
        rows = [r for r in rows if _matches_query(r, needle)]
    rows.sort(key=_sort_key)
    return {**envelope(config, fresh), "count": len(rows), "clients": rows}


def register(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name="asusrouter_list_clients", title="List clients", annotations=READ_ONLY)
    @tier("read")
    async def asusrouter_list_clients(
        node: Annotated[
            str | None, Field(description="Only clients attached to this node: its MAC or its label.")
        ] = None,
        connection: Annotated[
            ConnectionFilter | None, Field(description="Only wired or wireless clients, or one band.")
        ] = None,
        online: Annotated[
            bool | None,
            Field(description="true (default) for connected clients, false for offline ones, null for all."),
        ] = True,
        query: Annotated[
            str | None, Field(description="Case-insensitive text to find in a name, nickname, vendor, IP, or MAC.")
        ] = None,
    ) -> ClientsPayload:
        """List clients: who is on the network and where they are attached.

        <use_case>
        Find a device, see what is connected to a node or band, or list the guests. Each row has the client's
        name and where the name came from, its address, the node it is attached to, and, for wireless clients,
        the band, signal, and time connected.
        </use_case>

        <important_notes>
        - Read-only. By default only connected clients are listed; offline ones have no node or band.
        - `count` with the default arguments is the same number as `clients.online` in `asusrouter_get_status`.
        - AiMesh nodes are not clients and are never listed; see `asusrouter_get_topology`.
        - `online` is null for a MAC the router lists under a node but has no record of. It is not counted as
          online, and is listed only with `online: null`.
        - A wired client behind an unmanaged switch is credited to the router.
        - `guest` is null when the router has no record of the client. Fields the router does not report are null.
        </important_notes>
        """
        return await run_read(
            ctx,
            lambda data: build_clients(data, ctx.config, node=node, connection=connection, online=online, query=query),
        )
