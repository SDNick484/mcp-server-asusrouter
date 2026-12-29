"""``asusrouter_set_client_block``: block or unblock one client's internet access (spec section 11, plan row H2).

ASSUMPTION AR-020: the router keeps these blocks in its parental control rules, four ``>``-joined lists with one entry
per client, behind one master switch. A change sends all four lists back with only the named client's entry different,
and runs ``restart_firewall``. Every other entry goes back exactly as it was read; where that cannot be done, or where
the change would start or edit anyone's schedule, the tool refuses.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from mcp.server import MCPServer

from ..allowlist import SECRET_KEY
from ..context import AppContext
from ..derive import name_and_source
from ..errors import WriteRefused
from ..remote import tier
from ..tools import ACT_IDEMPOTENT
from ..writes import Change, ConfirmToken, FreshReader, Plan, WriteAction, WritePayload, run_write

TOOL: Final = "asusrouter_set_client_block"

_MAC_LIST: Final = "MULTIFILTER_MAC"
_NAME_LIST: Final = "MULTIFILTER_DEVICENAME"
_TYPE_LIST: Final = "MULTIFILTER_ENABLE"
_TIME_LIST: Final = "MULTIFILTER_MACFILTER_DAYTIME_V2"
_LISTS: Final = (_MAC_LIST, _NAME_LIST, _TYPE_LIST, _TIME_LIST)
_MASTER: Final = "MULTIFILTER_ALL"
_BLOCK_ALL: Final = "MULTIFILTER_BLOCK_ALL"  # read and shown, never written

_OFF: Final = "0"  # the entry is kept and does nothing
_BLOCK: Final = "2"  # no internet at any time
_DEFAULT_TIMEMAP: Final = "W03E21000700<W04122000800"  # what a new entry is given; a block does not use it
_WINDOW: Final = 12  # characters of one schedule window

# The limits the library assumes where the router does not state its own (ASSUMPTION AR-020).
MAX_ENTRIES: Final = 16
MAX_WINDOWS: Final = 128

# What a list sent back may hold. The framework refuses anything else too; this is so that the refusal says why.
_KEPT: Final = r"[A-Za-z0-9 _.,:<>/+*@#()=-]*"

_SET: Final = WriteAction(
    name="clients.set_rules",
    service="restart_firewall",
    params=dict.fromkeys(_LISTS, _KEPT),
    reads=(*_LISTS, _MASTER, _BLOCK_ALL),
)
_SET_AND_ENABLE: Final = WriteAction(
    name="clients.set_rules_and_enable",
    service="restart_firewall",
    params=dict.fromkeys(_LISTS, _KEPT),
    fixed={_MASTER: "1"},
    reads=(*_LISTS, _MASTER, _BLOCK_ALL),
)
ACTIONS: tuple[WriteAction, ...] = (_SET, _SET_AND_ENABLE)

_MAC = re.compile(r"([0-9A-F]{2}:){5}[0-9A-F]{2}")


def _refused(why: str) -> WriteRefused:
    return WriteRefused(f"{why} Nothing was changed.")


def _normalise(mac: str) -> str:
    return mac.strip().upper().replace("-", ":")


def _rows(values: Mapping[str, str]) -> list[list[str]]:
    """The four lists as one row per entry, ``[mac, name, type, timemap]``, with nothing but the separators decoded."""
    text = {key: values[key].replace("&#60", "<").replace("&#62", ">") for key in _LISTS}
    if not text[_MAC_LIST]:
        if any(text.values()):
            raise _refused("The router's list of client rules cannot be understood.")
        return []
    columns = [text[key].split(">") for key in _LISTS]
    if len({len(column) for column in columns}) != 1:
        raise _refused("The router's list of client rules cannot be understood.")
    return [list(row) for row in zip(*columns, strict=True)]


def _shown_name(record: Mapping[str, Any] | None, mac: str) -> str | None:
    """The client list's name for ``mac``, or ``None``: never one the deny rule for secrets matches."""
    if record is None:
        return None
    name, source = name_and_source(record, mac)
    return None if source == "mac" or SECRET_KEY.search(name) else name


def _access(kind: str, master: str) -> str:
    if kind != _BLOCK:
        return "allowed"
    return "blocked" if master == "1" else "block stored, not in force"


async def plan_client_block(fresh: FreshReader, mac: str, blocked: bool) -> Plan:
    if not _MAC.fullmatch(mac):
        raise _refused("That is not a MAC address: give six pairs, like AA:BB:CC:00:00:01.")
    values = await fresh.nvram(*_LISTS, _MASTER, _BLOCK_ALL)
    master = values[_MASTER]
    if master not in ("0", "1"):
        raise _refused("The router's parental control switch cannot be understood.")
    rows = _rows(values)
    mine = [index for index, row in enumerate(rows) if row[0].upper() == mac]
    if len(mine) > 1:
        raise _refused("The router has more than one rule for this client: tidy it in the web UI first.")

    nodes = (await fresh.source("onboarding"))["nodes"]
    if any(str(node.get("mac", "")).upper() == mac for node in nodes):
        raise _refused("That is the router or an AiMesh node, not a client.")
    records = await fresh.source("update_clients")
    if not mine and mac not in records:
        raise _refused("That client is not in the router's client list, and has no rule.")

    kind = rows[mine[0]][2] if mine else _OFF
    if kind not in (_OFF, _BLOCK):
        raise _refused(
            "This client's rule is a schedule, or a kind this server does not know, and this tool does not edit it: "
            "change it in the web UI."
        )

    def named(entry_mac: str) -> str:
        name = _shown_name(records.get(entry_mac), entry_mac)
        return f"{entry_mac} ({name})" if name else entry_mac

    before = _access(kind, master)
    block_all = values[_BLOCK_ALL] == "1"
    current: dict[str, str | None | list[str]] = {
        "client": mac,
        "name": _shown_name(records.get(mac), mac),
        "internet_access": before,
        "blocked_clients": [named(row[0].upper()) for row in rows if row[2] == _BLOCK],
        "parental_control": "on" if master == "1" else "off",
        "block_all": "on" if block_all else "off",
    }
    enable = blocked and master == "0"
    wanted = _BLOCK if blocked else _OFF
    if kind == wanted and not enable:
        return Plan(current)

    if enable and any(row[2] != _OFF for index, row in enumerate(rows) if index not in mine):
        raise _refused(
            "Parental control is off, and rules are stored for other clients that switching it on would start to "
            "enforce. Switch it on, or clear those rules, in the web UI first."
        )
    if mine:
        rows[mine[0]][2] = wanted
    else:
        rows.append([mac, mac, wanted, _DEFAULT_TIMEMAP])
        windows = sum(len(row[3].replace("<", "")) // _WINDOW for row in rows)
        if len(rows) > MAX_ENTRIES or windows > MAX_WINDOWS:
            raise _refused("The router's list of client rules is full: remove one in the web UI first.")

    params = {key: ">".join(row[column] for row in rows) for column, key in enumerate(_LISTS)}
    if not all(re.fullmatch(_KEPT, value) for value in params.values()):
        raise _refused(
            "A rule in the router's list holds a character this server cannot send back unchanged: rename that entry "
            "in the web UI first."
        )

    after = "blocked" if blocked else "allowed"
    changes = [Change("parental control", "off", "on")] if enable else []
    changes.append(Change(f"internet access of {mac}", before, after))
    effect = (
        "This client loses internet access but stays on the network."
        if blocked
        else "This client's internet block is removed."
    )
    effect += " The router's firewall restarts, which may briefly interrupt connections."
    if enable:
        effect += " Parental control is switched on; no other client has a rule that this starts to enforce."
    if block_all:
        effect += " The router's block-all switch is on and stays on, so every device still has no internet."
    return Plan(current, _SET_AND_ENABLE if enable else _SET, params, changes, effect)


def register(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name=TOOL, title="Block or unblock a client", annotations=ACT_IDEMPOTENT)
    @tier("everyday")
    async def asusrouter_set_client_block(mac: str, blocked: bool, confirm_token: ConfirmToken = None) -> WritePayload:
        """Block or unblock one client's internet access, by MAC address (from asusrouter_list_clients). The client
        stays on the network. Schedules are never edited, and other clients' rules are never changed."""
        address = _normalise(mac)
        return await run_write(
            ctx,
            tool=TOOL,
            args={"mac": address, "blocked": blocked},
            plan=lambda fresh: plan_client_block(fresh, address, blocked),
            confirm_token=confirm_token,
        )
