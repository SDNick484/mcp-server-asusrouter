"""``asusrouter_list_clients``: who is on the network, where they are attached, and how they are named.
Group ``clients``.

Two sources are joined by MAC. ``update_clients`` (the router's network map) has one record per client it has ever
seen, with names, address, signal, and whether it is online. ``onboarding`` says which AiMesh node each connected
client is attached to and over which connection (``2G_1``, ``5G_2``, ``6G_1``, ``wired_mac``), and carries the node
list that gives each node MAC its label. The record is the authority for names, the guest flag, and whether a client
is online; the attachment is the authority for node and band.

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
from ..derive import Band, NameSource, band_from_connection_key, is_guest, name_and_source
from ..remote import tier
from ..tools import READ_ONLY
from .common import Envelope, envelope, run_read

Connection = Literal["wired", "wireless"]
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
    online: bool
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


def _connection_from_record(record: Mapping[str, Any] | None) -> Connection | None:
    """``isWL`` is 0 for a wired client and a radio number otherwise; empty or absent is unknown.

    ASSUMPTION AR-011: isWL 0 means wired and any other value means wireless.
    """
    flag = _text(record.get("isWL")) if record else ""
    if not flag:
        return None
    return "wired" if flag == "0" else "wireless"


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


def _attachments(onboarding: Mapping[str, Any]) -> dict[str, list[tuple[str, str]]]:
    """Client MAC -> every ``(node MAC, connection key)`` the router lists it under (nearly always one)."""
    found: dict[str, list[tuple[str, str]]] = {}
    for node_mac, connections in onboarding.get("attached", {}).items():
        for key, macs in connections.items():
            for mac in macs:
                found.setdefault(mac, []).append((node_mac, key))
    return found


def _choose_attachment(candidates: list[tuple[str, str]], record: Mapping[str, Any] | None) -> tuple[str, str] | None:
    """The attachment to believe. The router occasionally lists one client under a node's wireless connection and
    under the router's ``wired_mac`` at once; the client's own record breaks the tie: the parent it names
    (``amesh_papMac``), then wired or wireless as ``isWL`` says. Still tied: the first by node MAC, then key.

    ASSUMPTION AR-011: a client listed under two nodes is where its own record puts it.
    """
    if not candidates:
        return None
    parent = _text(record.get("amesh_papMac")).upper() if record else ""
    wanted = _connection_from_record(record)

    def score(candidate: tuple[str, str]) -> int:
        node_mac, key = candidate
        kind: Connection = "wired" if key.startswith("wired") else "wireless"
        return 2 * (bool(parent) and node_mac == parent) + (kind == wanted)

    return min(sorted(candidates), key=lambda c: -score(c))


def _row(
    mac: str,
    record: Mapping[str, Any] | None,
    attachment: tuple[str, str] | None,
    router_mac: str | None,
    labels: Mapping[str, str | None],
) -> ClientRow:
    rec: Mapping[str, Any] = record or {}
    name, name_source = name_and_source(rec, mac)
    # ASSUMPTION AR-011: a record that says offline beats being listed under a node. Attached with no record at
    # all: connected.
    online = _text(rec.get("isOnline")) == "1" if record else True

    node_mac: str | None = None
    connection = _connection_from_record(record)
    band: Band | None = None
    if online:
        if attachment:
            node_mac, key = attachment
            connection = "wired" if key.startswith("wired") else "wireless"
            band = band_from_connection_key(key)
        elif record:
            # Connected but not in the router's per-node lists. Its record may name the parent node; a wired client
            # with no parent is behind a plain switch on the router's segment, which the spec (section 4) credits
            # to the router (ASSUMPTION AR-011). The band stays unknown: only a connection key names one.
            node_mac = _text(rec.get("amesh_papMac")).upper() or (router_mac if connection == "wired" else None)
    wireless = online and connection == "wireless"
    rssi = _number(rec.get("rssi")) if wireless else None
    return {
        "mac": mac,
        "ip": _or_none(rec.get("ip")),
        "name": name,
        "name_source": name_source,
        "nickname": _or_none(rec.get("nickName")),
        "dhcp_name": _or_none(rec.get("name")),
        "vendor": _or_none(rec.get("vendor")),
        "device_type": _or_none(rec.get("type")),
        "online": online,
        "connection": connection,
        "band": band,
        "node_mac": node_mac,
        "node_label": labels.get(node_mac) if node_mac else None,
        "guest": is_guest(rec) if record else None,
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
    router_mac = next(iter(labels), None)  # the AiMesh list names the router first
    attachments = _attachments(onboarding)

    rows = [
        _row(mac, records.get(mac), _choose_attachment(attachments.get(mac, []), records.get(mac)), router_mac, labels)
        for mac in sorted(set(records) | set(attachments))
    ]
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
            Field(description="true (default) for connected clients, false for offline ones, null for both."),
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
        - A wired client behind an unmanaged switch is credited to the router.
        - `guest` is null when the router has no record of the client. Fields the router does not report are null.
        </important_notes>
        """
        return await run_read(
            ctx,
            lambda data: build_clients(data, ctx.config, node=node, connection=connection, online=online, query=query),
        )
