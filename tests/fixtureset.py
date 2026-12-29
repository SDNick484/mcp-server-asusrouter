"""Load the fixture sets (``healthy``, ``stale_node``, and ``hook_fallback``) for tests. Nothing here talks to a router.

The sets live in ``src/asusrouter_mcp/sim/fixtures/<set>/``: one file per source the server reads. The first two
(``SETS``) are captures, sanitised by
``scripts/sanitise_capture.py`` from captures of real hardware (a ZenWiFi BT8 router with one ZenWiFi BD5 node
on ethernet backhaul). ``healthy`` has the node online; ``stale_node`` has it stuck offline while its link is up.
``hook_fallback`` is synthetic, not a capture: ``healthy`` with a stub for the client page and the same client records
as the ``get_clientlist`` hook's answer.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import asusrouter_mcp
from asusrouter_mcp.parse import (
    parse_clientlist_hook,
    parse_devicemap,
    parse_firmware,
    parse_hook,
    parse_onboarding,
    parse_port_status,
    parse_update_clients,
)

FIXTURES = Path(asusrouter_mcp.__file__).parent / "sim" / "fixtures"
SETS = ("healthy", "stale_node")  # the captured ones
HOOK_FALLBACK = "hook_fallback"
ALL_SETS = (*SETS, HOOK_FALLBACK)
FILES = (
    "onboarding.txt",
    "update_clients.txt",
    "port_status.json",
    "firmware.txt",
    "devicemap.xml",
    "hook_main.json",
    "hook_identity.json",
    "hook_wan.json",
    "hook_wlan.json",
)
HOOK_CLIENTS = "hook_clients.json"  # in hook_fallback only


def files_of(set_name: str) -> tuple[str, ...]:
    return (*FILES, HOOK_CLIENTS) if set_name == HOOK_FALLBACK else FILES


def read_fixture(set_name: str, name: str) -> str:
    return (FIXTURES / set_name / name).read_text(encoding="utf-8")


def all_fixture_files() -> list[Path]:
    return sorted(p for p in FIXTURES.rglob("*") if p.is_file())


@dataclass(frozen=True)
class Bundle:
    """One fixture set, parsed."""

    onboarding: dict[str, Any]
    update_clients: dict[str, dict[str, Any]]
    port_status: dict[str, dict[str, dict[str, Any]]]
    firmware: dict[str, Any]
    devicemap: dict[str, Any]
    hook_main: dict[str, Any]
    hook_identity: dict[str, Any]
    hook_wan: dict[str, Any]
    hook_wlan: dict[str, Any]

    def node(self, role: str) -> dict[str, Any]:
        """``router`` is the node whose MAC is the router's own LAN MAC; ``node`` is the (one) other."""
        router_mac = str(self.hook_identity["lan_hwaddr"]).upper()
        nodes: list[dict[str, Any]] = self.onboarding["nodes"]
        if role == "router":
            return next(n for n in nodes if str(n["mac"]).upper() == router_mac)
        others = [n for n in nodes if str(n["mac"]).upper() != router_mac]
        assert len(others) == 1, "the fixtures hold one AiMesh node besides the router"
        return others[0]

    def node_inputs(self, role: str) -> tuple[dict[str, Any], Mapping[str, Mapping[str, Any]] | None, int]:
        """The three arguments ``derive.node_state`` takes, for the router or the node."""
        node = self.node(role)
        mac = str(node["mac"]).upper()
        attached = self.onboarding["attached"].get(mac, {})
        return node, self.port_status.get(mac), sum(len(clients) for clients in attached.values())


@cache
def bundle(set_name: str) -> Bundle:
    def read(name: str) -> str:
        return read_fixture(set_name, name)

    if set_name == HOOK_FALLBACK:
        clients = parse_clientlist_hook(read(HOOK_CLIENTS))
    else:
        clients = parse_update_clients(read("update_clients.txt"))
    return Bundle(
        onboarding=parse_onboarding(read("onboarding.txt")),
        update_clients=clients,
        port_status=parse_port_status(read("port_status.json")),
        firmware=parse_firmware(read("firmware.txt")),
        devicemap=parse_devicemap(read("devicemap.xml")),
        hook_main=parse_hook(read("hook_main.json")),
        hook_identity=parse_hook(read("hook_identity.json")),
        hook_wan=parse_hook(read("hook_wan.json")),
        hook_wlan=parse_hook(read("hook_wlan.json")),
    )
