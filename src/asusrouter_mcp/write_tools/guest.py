"""``asusrouter_set_guest_network``: switches a guest network that exists on or off (spec section 11, issue #16).

ASUSWRT keeps guest networks in one of two ways, and the request for one is wrong for the other. The asusrouter library
tells them apart by ``mtlancfg`` in the router's feature list (2.0.3, ``modules/network/source.py`` lines 32 to 52):

- **Network profiles** (SDN, "Guest Network Pro"). ``sdn_rl`` lists the router's networks, one entry each: index, type,
  on or off, and, in the sixth column, the AP group that broadcasts it (``apg{n}_*``). This is the one kind this tool
  switches. The captures show that the tested firmware (3.0.0.6.102) has it: every client record there names a profile
  index and type, and the guests are in a ``LEGACY`` one.
- **Per band settings** (``wl{u}.{s}_bss_enabled``), on older firmware. No capture of such a router exists, so this tool
  refuses it, and it refuses a router whose answers do not clearly say which kind it has.

The change is the one the library makes (``modules/network/sdn.py`` lines 313 to 343): the entry's flag, the AP group's
flag, and ``restart_wireless;restart_sdn <index>``. ``sdn_rl`` is one setting, so the whole list is sent back. The
library rebuilds it from its parts; here one character is replaced and the rest is what was read, and a list for which
that cannot be promised is refused.

A network is named by its SSID, which ``asusrouter_get_wifi`` shows and which nothing here changes. An AP group's
security setting holds the Wi-Fi password: it is in no template, so it cannot be read.
"""

from __future__ import annotations

import re
from typing import Annotated, Final, NamedTuple

from mcp.server import MCPServer
from pydantic import Field

from ..context import AppContext
from ..errors import WriteRefused
from ..remote import tier
from ..tools import ACT_IDEMPOTENT
from ..writes import Change, ConfirmToken, FreshReader, Plan, StateValue, WriteAction, WritePayload, run_write

TOOL = "asusrouter_set_guest_network"
PROFILES_FLAG: Final = "mtlancfg"

# The profile indexes and AP group numbers there is a template for. Which ones a router hands out is not documented; the
# captures show profiles 0 to 5. One beyond these is refused, not reached for.
_INDEXES: Final = range(1, 17)
_GROUPS: Final = range(1, 17)

# One entry of sdn_rl: its index, type, flag, two columns this tool has no use for, its AP group, and the rest. The
# characters are the ones a request may carry (writes.py), so a list that matches can be sent back as it was read.
_TEXT = r"[A-Za-z0-9 _.,:/+*@#()=-]*"
_ENTRY = rf"<(0|[1-9][0-9]*)>({_TEXT})>([01])>{_TEXT}>{_TEXT}>({_TEXT})(?:>{_TEXT})*"
_LIST = rf"(?:{_ENTRY})+"

# The profile types that are guest networks, in capitals. LEGACY is the type of the guests in both captures
# (ASSUMPTION AR-004). Never one of the main network's (MAINFH, MAINBH, DEFAULT), nor one that serves something else.
_GUEST_TYPES: Final = frozenset({"GUEST", "LEGACY"})
_MAIN_TYPES: Final = frozenset({"MAINFH", "MAINBH"})  # their number names another kind of AP group (apm, not apg)

_GROUP_SETTINGS: Final = ("enable", "ssid", "timesched")  # of an AP group: never its security setting


def _action(index: int, group: int) -> WriteAction:
    return WriteAction(
        name=f"guest.set.{index}.{group}",
        service=f"restart_wireless;restart_sdn {index}",
        params={"sdn_rl": _LIST, f"apg{group}_enable": r"[01]"},
        reads=("rc_support", "sdn_rl", *(f"apg{group}_{name}" for name in _GROUP_SETTINGS)),
    )


# ASSUMPTION AR-022: one template for each profile index and AP group, all constants. The router's list says which one
# is the network that was asked for; a caller never does.
_BY_PLACE: Final = {(index, group): _action(index, group) for index in _INDEXES for group in _GROUPS}
ACTIONS: tuple[WriteAction, ...] = tuple(_BY_PLACE.values())

_FLAG = {"0": "off", "1": "on"}
# asusrouter 2.0.3, modules/network/enums.py ARNetworkSchedule.
_SCHEDULE = {"0": "none", "1": "weekly", "2": "one time"}


class _Profile(NamedTuple):
    number: int  # its index in the list's first column
    kind: str
    flag: str
    flag_at: int  # where in the list the flag is
    group: int | None


def _refuse(why: str) -> WriteRefused:
    return WriteRefused(f"{why} Nothing was changed.")


def _decode(raw: str) -> str:
    """ASSUMPTION AR-022: nvram_get may answer with the list's separators encoded (asusrouter 2.0.3,
    ``tools/readers/nvram_list.py`` decode). They are stored, and sent, as themselves."""
    return raw.replace("&#60", "<").replace("&#62", ">")


def _check_family(support: str, profiles: str) -> None:
    """Return only for a router that keeps its networks as profiles. ASSUMPTION AR-022: it says so in ``rc_support``
    and has some in ``sdn_rl``. Both, because either alone could be left over from other firmware."""
    features = support.split()
    if PROFILES_FLAG in features and profiles:
        return
    if features and PROFILES_FLAG not in features and not profiles:
        raise _refuse(
            "This router's firmware keeps guest networks as separate settings per band, not as network profiles, and "
            "this tool can only switch profiles. Use the router's web UI."
        )
    raise _refuse(
        "This tool cannot tell how this router keeps its guest networks: what it says about network profiles "
        f"({PROFILES_FLAG} in rc_support, and the list in sdn_rl) is missing or does not agree. Use the "
        "router's web UI."
    )


def _read_profiles(listed: str) -> list[_Profile]:
    if not re.fullmatch(_LIST, listed):
        raise _refuse(
            "The router's list of networks (sdn_rl) is not in a form this tool can send back with every other network "
            "unchanged. Use the router's web UI."
        )
    found = [
        _Profile(int(m[1]), m[2].upper(), m[3], m.start(3), int(m[4]) if re.fullmatch(r"[0-9]{1,3}", m[4]) else None)
        for m in re.finditer(_ENTRY, listed)
    ]
    if len({p.number for p in found}) != len(found):
        raise _refuse("The router's list of networks (sdn_rl) has two entries with one index. Use the router's web UI.")
    return found


async def _find(fresh: FreshReader, profiles: list[_Profile], ssid: str) -> tuple[_Profile, WriteAction, str, str]:
    """The one guest profile with this SSID, its template, and its AP group's flag and schedule."""
    guests = [p for p in profiles if p.kind in _GUEST_TYPES]
    known = [(p, p.group) for p in guests if p.group is not None and (p.number, p.group) in _BY_PLACE]
    settings = (
        await fresh.nvram(*(f"apg{g}_{name}" for g in sorted({g for _, g in known}) for name in _GROUP_SETTINGS))
        if known
        else {}
    )
    # The SSID as asusrouter_get_wifi shows it: without space around it, and otherwise exactly.
    named = [(p, g) for p, g in known if ssid and settings[f"apg{g}_ssid"].strip() == ssid]
    if len(named) > 1:
        raise _refuse("The router has more than one guest network with this name. Use the router's web UI.")
    if not named:
        unread = " At least one of the router's guest networks could not be read." if len(known) < len(guests) else ""
        raise _refuse(
            "No existing guest network has exactly this name, and this tool never creates one or switches any other "
            f"kind of network.{unread} asusrouter_get_wifi shows the names, under guest_networks."
        )
    profile, group = named[0]
    if any(p.group == group and p.number != profile.number and p.kind not in _MAIN_TYPES for p in profiles):
        raise _refuse("Another network shares this guest network's access points. Use the router's web UI.")
    enabled = settings[f"apg{group}_enable"]
    if enabled not in _FLAG:
        raise _refuse(
            "The router says this guest network's access points are neither on nor off. Try again in a minute."
        )
    return profile, _BY_PLACE[profile.number, group], enabled, settings[f"apg{group}_timesched"]


async def plan_guest(fresh: FreshReader, ssid: str, on: bool) -> Plan:
    router = await fresh.nvram("rc_support", "sdn_rl")
    listed = _decode(router["sdn_rl"])
    _check_family(router["rc_support"], listed)
    profile, action, enabled, timesched = await _find(fresh, _read_profiles(listed), ssid)
    schedule = _SCHEDULE.get(timesched, "unknown")
    # The library calls a network on only when both flags are (sdn.py lines 242 to 245). Both are shown, and "already
    # so" needs both, so that a change of which only half took is not reported as done.
    flags = {"profile_enabled": _FLAG[profile.flag], "access_points_enabled": _FLAG[enabled]}
    current: dict[str, StateValue] = {"ssid": ssid, "profile": profile.number, **flags, "schedule": schedule}
    wanted, word = ("1", "on") if on else ("0", "off")
    changes = [Change(name, before, word) for name, before in flags.items() if before != word]
    if not changes:
        return Plan(current)
    effect = (
        "The guest network comes on, with the name and password it already has."
        if on
        else "The guest network goes off, and every device on it is disconnected until it is on again."
    )
    effect += (
        " The router restarts its radios for this: every Wi-Fi device on every network, the main one included, drops "
        "for a moment. No other network's settings change."
    )
    if schedule != "none":
        effect += " The network has a schedule, or the router did not say; this leaves it, and it may switch it again."
    (group_field,) = set(action.params) - {"sdn_rl"}
    changed = listed[: profile.flag_at] + wanted + listed[profile.flag_at + 1 :]
    return Plan(current, action, {"sdn_rl": changed, group_field: wanted}, changes, effect)


def register(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name=TOOL, title="Switch a guest network on or off", annotations=ACT_IDEMPOTENT)
    @tier("everyday")
    async def asusrouter_set_guest_network(
        ssid: Annotated[
            str,
            Field(description="The guest network's name, exactly as asusrouter_get_wifi shows it in guest_networks."),
        ],
        on: Annotated[bool, Field(description="true to switch it on, false to switch it off.")],
        confirm_token: ConfirmToken = None,
    ) -> WritePayload:
        """Switch an existing guest network on or off, on all its bands.

        <use_case>
        Open the guest network for visitors, or close it when they have left.
        </use_case>

        <important_notes>
        - The router restarts its radios: every Wi-Fi device on every network, not only guests, drops for a moment. Say
          so before confirming.
        - The first call only previews. Show the preview, then confirm with its token.
        - It never creates a guest network, and never changes or shows a password.
        - It works only on firmware that keeps its networks as profiles, and refuses any other.
        </important_notes>
        """
        name = ssid.strip()
        return await run_write(
            ctx,
            tool=TOOL,
            args={"ssid": name, "on": on},
            plan=lambda fresh: plan_guest(fresh, name, on),
            confirm_token=confirm_token,
        )
