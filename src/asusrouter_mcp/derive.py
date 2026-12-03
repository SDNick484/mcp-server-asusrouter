"""What the router means, derived from the raw dicts ``parse.py`` returns.

The library gets several of these wrong on current firmware (it reads the connection suffix as a guest index, and
labels the BT8's 6 GHz radio ``5ghz2``), so they are worked out here from the router's own fields. Where the router
does not say, the answer is ``None`` or ``"unknown"``: nothing here guesses. Every rule that rests on unconfirmed
router behaviour cites its id in ``assumptions.py``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

Band = Literal["2.4GHz", "5GHz", "6GHz"]
NameSource = Literal["nickname", "dhcp", "vendor", "mac"]
Backhaul = Literal["ethernet", "2.4GHz", "5GHz", "6GHz", "unknown"]
NodeState = Literal["online", "stale", "offline"]

# ASSUMPTION AR-003: wl{n}_nband is the radio's true band (the captured BT8, whose interfaces are ra0, rai0, and
# rax0, reports 2, 1, and 4 for its 2.4, 5, and 6 GHz radios).
_NBAND: Mapping[str, Band] = {"2": "2.4GHz", "1": "5GHz", "4": "6GHz"}
_CONNECTION_PREFIX: Mapping[str, Band] = {"2G": "2.4GHz", "5G": "5GHz", "6G": "6GHz"}
_PARENT_FIELDS: Mapping[str, Band] = {"pap2g": "2.4GHz", "pap5g": "5GHz", "pap6g": "6GHz"}
ETHERNET_RE_PATH = "16"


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

    A wireless parent named in exactly one of ``pap2g``, ``pap5g``, ``pap6g`` gives that band. With no wireless
    parent at all, ``re_path`` 16 means ethernet (ASSUMPTION AR-001). Anything else (no parent and another
    ``re_path``, several parents, an MLO parent) is ``unknown``: the router does not say, so neither do we.
    """
    re_path = _text(node.get("re_path"))
    parents = [band for field, band in _PARENT_FIELDS.items() if _text(node.get(field))]
    if _text(node.get("papmlo")):
        return "unknown", re_path
    if len(parents) == 1:
        return parents[0], re_path
    if not parents and re_path == ETHERNET_RE_PATH:
        return "ethernet", re_path
    return "unknown", re_path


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
