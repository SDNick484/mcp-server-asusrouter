"""``asusrouter_set_port_forward``: add or remove one port forwarding rule (spec section 11, plan row H5).

A rule opens a LAN service to the whole internet, so this tool refuses whenever it is not sure:

- The router keeps the rules as one text, ``<name>external>ip>internal>protocol>source`` per rule, and takes it back
  whole. Every rule but the one asked about goes back exactly as it was read. A list with anything in it that this
  module cannot account for, or a character a write may not carry, is not rewritten at all.
- A new rule's host must be inside the router's own LAN subnet, as the router reports it.
- Nothing here switches port forwarding on or off, and nothing is added while it is off.

Only the list of the primary WAN is read and written.
"""

from __future__ import annotations

import ipaddress
import re
from typing import Annotated, Any, Final, Literal, NamedTuple

from mcp.server import MCPServer
from pydantic import Field

from ..context import AppContext
from ..derive import name_and_source
from ..errors import RouterError, WriteRefused
from ..remote import tier
from ..tools import ACT_IDEMPOTENT
from ..writes import (
    MAX_VALUE,
    Change,
    ConfirmToken,
    FreshReader,
    Plan,
    StateValue,
    WriteAction,
    WritePayload,
    run_write,
)

TOOL: Final = "asusrouter_set_port_forward"
CONFIRM: Final = "Change which port of a device on this network the whole internet can reach?"

# ASSUMPTION AR-026: the keys, the row format, and that saving the whole list and restarting the firewall is enough.
_LIST: Final = "vts_rulelist"
_STATE: Final = "vts_enable_x"
_LAN_IP: Final = "lan_ipaddr"
_LAN_MASK: Final = "lan_netmask"

SET = WriteAction(
    name="port_forward.set",
    service="restart_firewall",
    params={_LIST: r"(<[^<>]*(>[^<>]*){4,6})*"},
    reads=(_STATE, _LIST, _LAN_IP, _LAN_MASK),
)
ACTIONS = (SET,)

# What the framework lets a value hold. A list with anything else in it could not be sent back as it is.
_SENDABLE: Final = re.compile(r"[A-Za-z0-9 _.,:<>/+*@#()=-]*")
# A new rule's name: narrower than the list allows.
_NAME: Final = re.compile(r"[A-Za-z0-9_.-](?:[A-Za-z0-9 _.-]{0,28}[A-Za-z0-9_.-])?")
_PORTS: Final = re.compile(r"([1-9][0-9]{0,4})(?::([1-9][0-9]{0,4}))?")
_PROTOCOLS: Final = {"TCP": {"TCP"}, "UDP": {"UDP"}, "BOTH": {"TCP", "UDP"}, "OTHER": set[str]()}

Spans = tuple[tuple[int, int], ...]


class Rule(NamedTuple):
    row: str  # exactly as the router had it, without its leading "<"
    name: str
    external: str
    ip: str
    internal: str
    protocol: str
    source: str
    spans: Spans  # the external ports it covers; none for a raw protocol rule


def _refuse(why: str) -> WriteRefused:
    return WriteRefused(f"{why} Nothing was changed.")


def _unreadable(why: str) -> WriteRefused:
    return _refuse(
        f"The router's port forwarding list {why}, so it cannot be rewritten without risk to the rules in it. "
        "Edit the rules in the router's web UI."
    )


def _span(text: str) -> tuple[int, int] | None:
    """One port, or one ``low:high`` range."""
    match = _PORTS.fullmatch(text)
    if match is None:
        return None
    low = int(match[1])
    high = low if match[2] is None else int(match[2])
    if high > 65535 or (match[2] is not None and high <= low):
        return None
    return low, high


def _rules(raw: str) -> list[Rule]:
    """The list as rules, each keeping its own text, so that ``_join`` gives back exactly what was read."""
    # ASSUMPTION AR-026: nvram_get may spell the separators &#60 and &#62.
    text = raw.replace("&#60", "<").replace("&#62", ">")
    if text != raw and ("<" in raw or ">" in raw):
        raise _unreadable("spells its separators two ways")
    if not _SENDABLE.fullmatch(text):
        raise _unreadable("has a character in it that a change may not send")
    if not text:
        return []
    if not text.startswith("<"):
        raise _unreadable("does not start with a rule")
    rules = []
    for row in text[1:].split("<"):
        fields = row.split(">")
        # Five columns: an empty last one left out. Seven: the empty one asusrouter 1.21.4 adds.
        if not 5 <= len(fields) <= 7 or (len(fields) == 7 and fields[6]):
            raise _unreadable("has a rule with the wrong number of columns")
        name, external, ip, internal, protocol = fields[:5]
        if protocol not in _PROTOCOLS:
            raise _unreadable("has a rule with a protocol this server does not know")
        spans: Spans = ()
        if _PROTOCOLS[protocol]:
            found = [_span(part) for part in external.split(",")]
            spans = tuple(span for span in found if span is not None)
            if len(spans) != len(found):
                raise _unreadable("has a rule whose external ports this server cannot read")
        source = fields[5] if len(fields) > 5 else ""
        rules.append(Rule(row, name, external, ip, internal, protocol, source, spans))
    return rules


def _join(rules: list[Rule]) -> str:
    return "".join(f"<{rule.row}" for rule in rules)


def _show(rule: Rule) -> str:
    port = rule.internal or "same port"
    source = f" from {rule.source}" if rule.source else ""
    return f"{rule.name or '(unnamed)'}: {rule.protocol} {rule.external} -> {rule.ip}:{port}{source}"


def _covers(rule: Rule, protocol: str, span: tuple[int, int]) -> bool:
    """Whether ``rule`` forwards any of these ports on any of these protocols, from any source."""
    return bool(_PROTOCOLS[rule.protocol] & _PROTOCOLS[protocol]) and any(
        low <= span[1] and span[0] <= high for low, high in rule.spans
    )


def _check_target(lan_ip: str, router_ip: str, mask: str) -> None:
    """``lan_ip`` must be a host inside the router's own LAN subnet. ASSUMPTION AR-026: these two keys say it."""
    try:
        router = ipaddress.IPv4Address(router_ip)
        network = ipaddress.IPv4Network((router, mask), strict=False)
    except ValueError:
        network = None
    # str(netmask) == mask: ipaddress also takes a host mask, which would mean another subnet altogether.
    if network is None or str(network.netmask) != mask or not 8 <= network.prefixlen <= 30:
        raise _refuse("The router's LAN subnet cannot be read, so no address can be checked against it.")
    try:
        target = ipaddress.IPv4Address(lan_ip)
    except ValueError:
        raise _refuse("lan_ip is not an IPv4 address.") from None
    if target not in network:
        raise _refuse(f"{target} is not inside the router's LAN subnet, {network}.")
    if target == router:
        raise _refuse(f"{target} is the router's own address: forwarding to it would expose the router itself.")
    if target == network.network_address:
        raise _refuse(f"{target} is the subnet's network address, not a device.")
    if target == network.broadcast_address:
        raise _refuse(f"{target} is the subnet's broadcast address, not a device.")


async def _host(fresh: FreshReader, ip: str) -> str:
    """``ip`` with the client list's name for it. A connected client's name wins over a remembered one's."""
    try:
        records: dict[str, dict[str, Any]] = await fresh.source("update_clients")
    except RouterError:
        return f"{ip} (name unknown: the client list could not be read)"
    found = {mac: rec for mac, rec in records.items() if str(rec.get("ip", "")).strip() == ip}
    online = {mac: rec for mac, rec in found.items() if str(rec.get("isOnline")) == "1"}
    names = sorted(name_and_source(rec, mac)[0] for mac, rec in (online or found).items())
    return f"{ip} ({' or '.join(names) if names else 'no name in the client list'})"


async def plan_port_forward(
    fresh: FreshReader,
    action: Literal["add", "remove"],
    external_port: str,
    protocol: Literal["TCP", "UDP", "BOTH"],
    lan_ip: str | None,
    internal_port: int | None,
    name: str | None,
) -> Plan:
    span = _span(external_port)
    if span is None:
        raise _refuse("external_port is one port from 1 to 65535, or one range written low:high.")
    ranged = span[0] != span[1]
    if action == "remove":
        if lan_ip is not None or internal_port is not None or name is not None:
            raise _refuse("Removing a rule takes only external_port and protocol.")
    else:
        if lan_ip is None:
            raise _refuse("Adding a rule needs lan_ip, the address of the device to expose.")
        if name is None or not _NAME.fullmatch(name):
            raise _refuse(
                "Adding a rule needs a name of 1 to 30 letters, digits, spaces, dots, hyphens, or underscores, not "
                "starting or ending with a space."
            )
        if ranged and internal_port is not None:
            raise _refuse("A range is forwarded to the same port numbers: leave internal_port out.")
        if internal_port is not None and not 1 <= internal_port <= 65535:
            raise _refuse("internal_port is a port from 1 to 65535.")

    values = await fresh.nvram(_STATE, _LIST, _LAN_IP, _LAN_MASK)
    state = {"0": "off", "1": "on"}.get(values[_STATE])
    if state is None:
        raise _refuse("The router does not say whether port forwarding is on or off.")
    rules = _rules(values[_LIST])
    current: dict[str, StateValue] = {"port_forwarding": state, "rules": [_show(rule) for rule in rules]}
    wanted = f"{protocol} port{'s' if ranged else ''} {external_port}"
    setting = f"port forwarding rule {protocol} {external_port}"
    covering = [rule for rule in rules if _covers(rule, protocol, span)]

    if action == "remove":
        exact = [rule for rule in rules if rule.protocol == protocol and rule.spans == (span,)]
        if not covering:
            return Plan(current)
        others = [rule for rule in covering if rule not in exact]
        if not exact:
            raise _refuse(
                f"No rule is exactly {wanted}, though at least one covers part of it: {'; '.join(map(_show, others))}. "
                "Name a rule by its own external port and protocol."
            )
        if len(covering) != 1:
            raise _refuse(
                f"More than one rule covers {wanted}: {'; '.join(map(_show, covering))}. Remove them in the router's "
                "web UI."
            )
        gone = exact[0]
        kept = [rule for rule in rules if rule is not gone]
        effect = (
            f"The internet can no longer reach {await _host(fresh, gone.ip)} through {wanted} of the router. "
            "Every other rule is kept as it is. The router restarts its firewall, which may interrupt connections."
        )
        if state == "off":
            effect += " Port forwarding is off, so this rule was not in effect, and it stays off."
        return Plan(current, SET, {_LIST: _join(kept)}, [Change(setting, _show(gone), None)], effect)

    assert lan_ip is not None and name is not None
    # A range is written with no internal port (ASSUMPTION AR-026: the router keeps the port numbers).
    internal = "" if ranged else str(internal_port or span[0])
    _check_target(lan_ip, values[_LAN_IP], values[_LAN_MASK])
    if state == "off":
        raise _refuse(
            "Port forwarding is off on the router, and this tool does not switch it on. A rule saved now would open "
            "the port later, unannounced. Switch it on in the router's web UI first, after checking the rules that "
            "would take effect with it."
        )
    row = f"{name}>{external_port}>{lan_ip}>{internal}>{protocol}>"
    mine = (name, external_port, lan_ip, internal, protocol, "")
    # Compared by column, so a router that writes the row back with a column more or less still reads as added.
    if len(covering) == 1 and covering[0][1:7] == mine:
        return Plan(current)
    if covering:
        raise _refuse(f"The router already forwards {wanted}, or part of it: {'; '.join(map(_show, covering))}.")
    new = f"{_join(rules)}<{row}"
    if len(new) > MAX_VALUE:
        raise _refuse("The port forwarding list would be too long to send. Edit the rules in the router's web UI.")
    port = "on the same port numbers" if ranged else f"on its port {internal}"
    effect = (
        f"Anyone on the internet will be able to reach {await _host(fresh, lan_ip)} {port}, through {wanted} of the "
        "router. Only this rule is added. The router restarts its firewall, which may interrupt connections."
    )
    added = Rule(row, *mine, spans=(span,))
    return Plan(current, SET, {_LIST: new}, [Change(setting, None, _show(added))], effect)


def register(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name=TOOL, title="Add or remove a port forward", annotations=ACT_IDEMPOTENT)
    @tier("costly", confirm=CONFIRM)
    async def asusrouter_set_port_forward(
        action: Literal["add", "remove"],
        external_port: Annotated[
            str, Field(description="The port the internet connects to: one port (8080), or one range (8000:8010).")
        ],
        protocol: Literal["TCP", "UDP", "BOTH"],
        lan_ip: Annotated[str | None, Field(description="add only: the LAN address of the device to expose.")] = None,
        internal_port: Annotated[
            int | None,
            Field(description="add only: the device's port, if it differs from external_port. Not with a range."),
        ] = None,
        name: Annotated[str | None, Field(description="add only: a short name for the rule.")] = None,
        confirm_token: ConfirmToken = None,
    ) -> WritePayload:
        """Add or remove one port forwarding rule, which lets the internet reach a device on the network.

        <use_case>
        Only when the owner asks to open or close a port. Read the preview's effect to them before confirming: it
        names the device and port that become reachable from the internet.
        </use_case>
        """
        args = {
            "action": action,
            "external_port": external_port.strip(),
            "protocol": protocol,
            "lan_ip": None if lan_ip is None else lan_ip.strip(),
            "internal_port": internal_port,
            "name": name,
        }
        return await run_write(
            ctx,
            tool=TOOL,
            args=args,
            plan=lambda fresh: plan_port_forward(
                fresh,
                action,
                external_port.strip(),
                protocol,
                None if lan_ip is None else lan_ip.strip(),
                internal_port,
                name,
            ),
            confirm_token=confirm_token,
        )
