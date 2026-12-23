"""What the router means, derived from the raw dicts ``parse.py`` returns.

The library gets several of these wrong on current firmware (it reads the connection suffix as a guest index, and
labels the BT8's 6 GHz radio ``5ghz2``), so they are worked out here from the router's own fields. Where the router
does not say, the answer is ``None`` or ``"unknown"``: nothing here guesses. Every rule that rests on unconfirmed
router behaviour cites its id in ``assumptions.py``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Literal, NamedTuple

from typing_extensions import TypedDict

Band = Literal["2.4GHz", "5GHz", "6GHz"]
Connection = Literal["wired", "wireless"]
NameSource = Literal["nickname", "dhcp", "vendor", "mac"]
Backhaul = Literal["ethernet", "2.4GHz", "5GHz", "6GHz", "mlo", "unknown"]
NodeState = Literal["online", "stale", "offline"]

# ASSUMPTION AR-003: wl{n}_nband is the radio's true band (the captured BT8, whose interfaces are ra0, rai0, and
# rax0, reports 2, 1, and 4 for its 2.4, 5, and 6 GHz radios).
_NBAND: Mapping[str, Band] = {"2": "2.4GHz", "1": "5GHz", "4": "6GHz"}
_CONNECTION_PREFIX: Mapping[str, Band] = {"2G": "2.4GHz", "5G": "5GHz", "6G": "6GHz"}
_PARENT_FIELDS: Mapping[str, Band] = {"pap2g": "2.4GHz", "pap5g": "5GHz", "pap6g": "6GHz"}
# Per band: the node's own AP MAC (``ap{band}``), its parent's MAC (``pap{band}``), and its uplink signal.
_AP_FIELD: Mapping[Band, str] = {"2.4GHz": "ap2g", "5GHz": "ap5g", "6GHz": "ap6g"}
_PARENT_FIELD: Mapping[Band, str] = {"2.4GHz": "pap2g", "5GHz": "pap5g", "6GHz": "pap6g"}
_RSSI_FIELD: Mapping[Band, str] = {"2.4GHz": "rssi2g", "5GHz": "rssi5g", "6GHz": "rssi6g"}

# ASSUMPTION AR-015: the ``re_path`` values below are copied from the asusrouter library, which decodes them from
# the same onboarding answer: 1.21.4, ``asusrouter.modules.endpoint.onboarding`` lines 38 to 49 (``RE_PATH_WIRED``,
# ``RE_PATH_WIRELESS``), and 2.0.2, ``asusrouter.modules.aimesh.topology`` lines 358 to 498 (which adds 512 for an
# MLO backhaul). This repo does not import them. None of them was seen on hardware except 16 and 0 (ASSUMPTION AR-001).
_RE_PATH_ETHERNET = frozenset({1, 16, 32, 64})  # the uplink port index: ports 1 to 4
_RE_PATH_BAND: Mapping[int, Band] = {2: "2.4GHz", 4: "5GHz", 6: "5GHz", 8: "5GHz", 10: "5GHz", 128: "6GHz"}
_RE_PATH_MLO = 512

# ASSUMPTION AR-015: the wired link rate is a letter code (asusrouter 2.0.2, ``asusrouter.modules.ports.legacy``
# lines 33 to 41). ``X`` is link down, and any other code is not a rate.
_LINK_RATE_MBPS: Mapping[str, int] = {"t": 10, "M": 100, "G": 1000, "Q": 2500, "F": 5000, "T": 10000}

BANDS: tuple[Band, ...] = ("2.4GHz", "5GHz", "6GHz")

_INTEGER = re.compile(r"-?\d+")


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def band_from_nband(value: str | None) -> Band | None:
    """The band a radio's ``wl{n}_nband`` names, or ``None`` (empty, or a value we have not seen). Never guessed."""
    return _NBAND.get(_text(value))


def band_from_connection_key(key: str) -> Band | None:
    """The band in a ``get_allclientlist`` connection key (``2G_1``, ``5G_2``, ``6G_1``); ``None`` for wired."""
    return _CONNECTION_PREFIX.get(key.split("_", 1)[0])


def name_and_source(record: Mapping[str, Any], mac: str) -> tuple[str, NameSource]:
    """The client's display name and where it came from.

    Precedence: the user's nickname, then the DHCP or discovery name unless it is just the vendor again (the router
    fills ``name`` with the vendor when it has nothing better), then the vendor, then the MAC.
    """
    nickname = _text(record.get("nickName"))
    if nickname:
        return nickname, "nickname"
    name, vendor = _text(record.get("name")), _text(record.get("vendor"))
    if name and name.casefold() != vendor.casefold():
        return name, "dhcp"
    if vendor:
        return vendor, "vendor"
    return mac, "mac"


def is_guest(record: Mapping[str, Any]) -> bool:
    """Whether the client is on a guest network, from the record's ``isGN``; never from the connection suffix.

    ASSUMPTION AR-004: ``isGN`` is empty for the main network and names the guest network otherwise. Both captures
    show ``""`` for every client on the main network (``sdn_type`` MAINFH) and ``"2"`` for the clients on the guest
    network in slot 2 (``sdn_type`` LEGACY). ``"0"`` is read as "not a guest network" too.
    """
    return _text(record.get("isGN")) not in ("", "0")


def decode_backhaul(node: Mapping[str, Any]) -> tuple[Backhaul, str]:
    """How an AiMesh node reaches its parent, and the raw ``re_path`` it was read from.

    ``re_path`` decides first (ASSUMPTION AR-015): 1, 16, 32, and 64 are ethernet, 2 is 2.4 GHz, 4, 6, 8, and 10 are
    5 GHz, 128 is 6 GHz, and 512 is MLO. Anything else, including 0 and empty (what a stale or offline node reports),
    is not decoded from ``re_path``. The upstream library calls 8 the second 5 GHz radio on a tri-band router; that
    rule is not applied here, because this payload knows three bands (2.4, 5, and 6 GHz) and no second 5 GHz one.

    The parent fields ``pap2g``, ``pap5g``, ``pap6g``, and ``papmlo`` are a cross-check, never a guess: when
    ``re_path`` is known and a parent field names something else (another band, or a parent on a cable node), or
    several parents are named, the router contradicts itself and the answer is ``unknown``. An MLO backhaul is
    ``mlo`` whichever per-band parent fields are also filled in, since its links span bands. When ``re_path`` is not
    a value above and exactly one band parent field is set, that band is the answer, as it was before ``re_path`` was
    decoded. An MLO parent alone is not enough to name anything.
    """
    re_path = _text(node.get("re_path"))
    parents = [band for field, band in _PARENT_FIELDS.items() if _text(node.get(field))]
    mlo_parent = bool(_text(node.get("papmlo")))
    value = int(re_path) if _INTEGER.fullmatch(re_path) else None
    known: Backhaul | None = None
    if value is not None:
        if value in _RE_PATH_ETHERNET:
            known = "ethernet"
        elif value in _RE_PATH_BAND:
            known = _RE_PATH_BAND[value]
        elif value == _RE_PATH_MLO:
            known = "mlo"
    named = len(parents) + int(mlo_parent)
    if known is None:
        return (parents[0] if named == 1 and parents else "unknown"), re_path
    if known == "mlo" or named == 0:
        return known, re_path
    if named == 1 and parents == [known]:
        return known, re_path
    return "unknown", re_path


class BackhaulDetails(TypedDict):
    rssi_dbm: int | None  # the node's uplink signal, wireless backhaul only
    link_rate_mbps: int | None  # the node's uplink rate, wired backhaul only
    parent_mac: str | None  # the MAC of the node the backhaul goes to


def _mac(value: Any) -> str:
    return _text(value).upper()


def _rssi(node: Mapping[str, Any], band: Band) -> int | None:
    text = _text(node.get(_RSSI_FIELD[band]))
    return int(text) if _INTEGER.fullmatch(text) else None


def _wired_rate(node: Mapping[str, Any]) -> int | None:
    """The one known rate among the node's wired ports, or ``None`` (down, unknown code, or ports that disagree)."""
    wired = node.get("wired_port")
    ports = wired.get("wan_port") if isinstance(wired, Mapping) else None
    if not isinstance(ports, Mapping):
        return None
    rates = {
        _LINK_RATE_MBPS[code]
        for port in ports.values()
        if isinstance(port, Mapping) and (code := _text(port.get("link_rate"))) in _LINK_RATE_MBPS
    }
    return rates.pop() if len(rates) == 1 else None


def _only(macs: list[str]) -> str | None:
    return macs[0] if len(macs) == 1 else None


def _wireless_parent(node: Mapping[str, Any], others: list[Mapping[str, Any]], band: Band) -> str | None:
    wanted = _mac(node.get(_PARENT_FIELD[band]))
    if not wanted:
        return None
    return _only([_mac(o.get("mac")) for o in others if _mac(o.get(_AP_FIELD[band])) == wanted])


def _wired_parent(node: Mapping[str, Any], others: list[Mapping[str, Any]]) -> str | None:
    me = _mac(node.get("mac"))
    if not me:
        return None

    def lists_me(other: Mapping[str, Any]) -> bool:
        listed = other.get("wired_mac")
        return isinstance(listed, list | tuple) and me in {_mac(m) for m in listed}

    return _only([_mac(o.get("mac")) for o in others if lists_me(o)])


def backhaul_details(
    node: Mapping[str, Any], nodes: Sequence[Mapping[str, Any]], backhaul: Backhaul
) -> BackhaulDetails:
    """Signal, link rate, and parent of the node's backhaul, given what ``decode_backhaul`` said it is.

    ASSUMPTION AR-015: ``rssi{band}`` is the node's uplink signal in dBm, the wired link rate is the letter code in
    ``wired_port.wan_port.*.link_rate``, and a wireless parent is the node whose ``ap{band}`` equals this node's
    ``pap{band}`` (a cable parent is the node whose ``wired_mac`` lists this node). Each is ``None`` when the router
    does not report it, is not a number or a known code, matches no node or more than one, or the backhaul is
    ``unknown`` or ``mlo`` (an MLO backhaul spans bands, and no capture shows which field carries its signal or
    parent, so nothing is picked). A signal is kept only as a whole number.
    """
    none: BackhaulDetails = {"rssi_dbm": None, "link_rate_mbps": None, "parent_mac": None}
    me = _mac(node.get("mac"))
    others = [o for o in nodes if _mac(o.get("mac")) != me]
    if backhaul == "ethernet":
        return {**none, "link_rate_mbps": _wired_rate(node), "parent_mac": _wired_parent(node, others)}
    if backhaul in ("2.4GHz", "5GHz", "6GHz"):
        return {**none, "rssi_dbm": _rssi(node, backhaul), "parent_mac": _wireless_parent(node, others, backhaul)}
    return none


def node_state(
    node: Mapping[str, Any], ports: Mapping[str, Mapping[str, Any]] | None, attached_clients: int
) -> tuple[NodeState, list[str]]:
    """``online``, ``stale``, or ``offline``, with the evidence observed.

    - ``online``: the router reports the node online (``online`` is 1). Nothing else is checked.
    - ``stale``: the router reports it offline, yet there is a sign of life: a port link up in
      ``get_port_status.cgi`` (``port_link_up``) or clients attached under it (``clients_attached``).
      ASSUMPTION AR-002: such a node is alive with its management services down.
    - ``offline``: reported offline with no sign of life. A powered-off node lands here, never in ``stale``.

    Blank port labels (``port_labels_blank``: the node has ports and every label is empty) are recorded as
    supporting evidence, but never make a node stale on their own.
    """
    if _text(node.get("online")) == "1":
        return "online", []
    evidence = []
    if ports and any(_text(port.get("is_on")) == "1" for port in ports.values()):
        evidence.append("port_link_up")
    if attached_clients > 0:
        evidence.append("clients_attached")
    alive = bool(evidence)
    if ports and all(not _text(port.get("ui_display")) for port in ports.values()):
        evidence.append("port_labels_blank")
    return ("stale" if alive else "offline"), evidence


# --- clients: who is online, and where ------------------------------------------------------------------------------


class PlacedClient(NamedTuple):
    """One client: whether it is online, and, unless it is offline, where it is attached."""

    mac: str
    record: Mapping[str, Any] | None  # its ``update_clients`` record; None when the router has none
    online: bool | None  # None: the router lists it under a node but has no record of it, so it does not say
    connection: Connection | None
    band: Band | None
    node_mac: str | None


class ClientTally(TypedDict):
    online: int
    wired: int
    wireless: dict[Band, int]


def attached_under(onboarding: Mapping[str, Any], mac: str) -> int:
    """Distinct MACs the router lists under the node ``mac``, over any connection. A sign of life for the node
    (``node_state``), not a count of online clients: that is ``count_clients``."""
    under = onboarding.get("attached", {}).get(mac, {})
    return len({m for macs in under.values() for m in macs if m != mac})


def _connection_from_key(key: str) -> Connection:
    return "wired" if key.startswith("wired") else "wireless"


def _connection_from_record(record: Mapping[str, Any] | None) -> Connection | None:
    """``isWL`` is 0 for a wired client and a radio number otherwise; empty or absent is unknown.

    ASSUMPTION AR-011: isWL 0 means wired and any other value means wireless.
    """
    flag = _text(record.get("isWL")) if record else ""
    if not flag:
        return None
    return "wired" if flag == "0" else "wireless"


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
    parent = _mac(record.get("amesh_papMac")) if record else ""
    wanted = _connection_from_record(record)

    def score(candidate: tuple[str, str]) -> int:
        node_mac, key = candidate
        return 2 * (bool(parent) and node_mac == parent) + (_connection_from_key(key) == wanted)

    return min(sorted(candidates), key=lambda c: -score(c))


def _place(
    mac: str, record: Mapping[str, Any] | None, attachment: tuple[str, str] | None, router_mac: str | None
) -> PlacedClient:
    online = _text(record.get("isOnline")) == "1" if record else None
    connection = _connection_from_record(record)
    if online is False:
        return PlacedClient(mac, record, online, connection, None, None)
    if attachment:
        node_mac, key = attachment
        return PlacedClient(mac, record, online, _connection_from_key(key), band_from_connection_key(key), node_mac)
    # Online but not in the router's per-node lists. Its record may name the parent node; a wired client with no
    # parent is behind a plain switch on the router's segment, which the spec (section 4) credits to the router
    # (ASSUMPTION AR-011). The band stays unknown: only a connection key names one.
    parent = _mac(record.get("amesh_papMac")) if record else ""
    return PlacedClient(
        mac, record, online, connection, None, parent or (router_mac if connection == "wired" else None)
    )


def place_clients(onboarding: Mapping[str, Any], records: Mapping[str, Mapping[str, Any]]) -> list[PlacedClient]:
    """Every client the router knows, by MAC: the one place that says which are online and where they are.

    ``onboarding`` gives the attachments and the AiMesh nodes, ``records`` is ``update_clients``. A client is online
    when its own record says so (``isOnline`` 1), which is the list the web UI's Network Map shows
    (HARDWARE_VALIDATION.md, step 9):

    - An AiMesh node (or the router) is not a client, though the router lists a cabled node as one: it is left out.
    - A record that says offline beats being listed under a node, and an online client that is in no node's list still
      counts (ASSUMPTION AR-011).
    - A MAC listed under a node with no record has ``online`` None: Network Map does not show it, and the router does
      not say it is offline (ASSUMPTION AR-011).
    """
    nodes = [mac for node in onboarding.get("nodes", []) if (mac := _mac(node.get("mac")))]
    router_mac = nodes[0] if nodes else None  # the AiMesh list names the router first
    attachments = _attachments(onboarding)
    return [
        _place(mac, records.get(mac), _choose_attachment(attachments.get(mac, []), records.get(mac)), router_mac)
        for mac in sorted((set(records) | set(attachments)) - set(nodes))
    ]


def count_clients(clients: Iterable[PlacedClient]) -> ClientTally:
    """The online clients among ``clients``, each once. One whose band (or connection) the router does not report is
    in ``online`` only, so ``wired`` and the bands can add up to less."""
    found = [c for c in clients if c.online]
    return {
        "online": len(found),
        "wired": sum(c.connection == "wired" for c in found),
        "wireless": {band: sum(c.band == band for c in found) for band in BANDS},
    }
