"""The rules every write tool keeps (``write_tools/``), checked over whichever exist. A new one adds its name to
``WRITE_TOOLS`` and its templates to ``TEMPLATES``; its own behaviour is tested in ``tests/test_write_<module>.py``.

The checks loop rather than parametrize: a parametrized test over an empty list would be a skip."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp import Client
from mcp.server import MCPServer

from asusrouter_mcp import server, write_tools
from asusrouter_mcp.config import load_config
from asusrouter_mcp.remote import tier, tier_of
from asusrouter_mcp.tools import READ_ONLY
from asusrouter_mcp.writes import WriteAction

from . import writeprobe
from .contract import SNAPSHOTS, assert_schema_snapshot
from .test_guardrails import ROOT, SRC

README = ROOT / "README.md"

pytestmark = pytest.mark.anyio

# Every write tool, in the order tools/list gives them. One name per line, under its comment.
WRITE_TOOLS: tuple[str, ...] = (
    # block or unblock a client
    "asusrouter_set_client_block",
    # guest network on or off
    "asusrouter_set_guest_network",
    # LEDs on or off
    "asusrouter_set_leds",
    # port forward add or remove
    "asusrouter_set_port_forward",
    # reboot the router or one node
    "asusrouter_reboot",
)

# Those of them that need ASUSROUTER_ENABLE_DISRUPTIVE too. One name per line.
DISRUPTIVE_TOOLS: tuple[str, ...] = ("asusrouter_reboot",)

# Every template a write tool may send: action name -> (mode, service, fields). Pinned, so that a change to what the
# router can be asked to do shows in review on its own line.
TEMPLATES: dict[str, tuple[str, str | None, tuple[str, ...]]] = {
    # block or unblock a client
    "clients.set_rules": (
        "apply",
        "restart_firewall",
        ("MULTIFILTER_DEVICENAME", "MULTIFILTER_ENABLE", "MULTIFILTER_MAC", "MULTIFILTER_MACFILTER_DAYTIME_V2"),
    ),
    "clients.set_rules_and_enable": (
        "apply",
        "restart_firewall",
        (
            "MULTIFILTER_ALL",
            "MULTIFILTER_DEVICENAME",
            "MULTIFILTER_ENABLE",
            "MULTIFILTER_MAC",
            "MULTIFILTER_MACFILTER_DAYTIME_V2",
        ),
    ),
    # guest network on or off
    **{  # one per profile index i and AP group g
        f"guest.set.{i}.{g}": ("apply", f"restart_wireless;restart_sdn {i}", (f"apg{g}_enable", "sdn_rl"))
        for i in range(1, 17)
        for g in range(1, 17)
    },
    # LEDs on or off
    "leds.set": ("apply", "start_ctrl_led", ("led_val",)),
    # port forward add or remove
    "port_forward.set": ("apply", "restart_firewall", ("vts_rulelist",)),
    # reboot the router or one node
    "reboot.router": ("apply", "reboot", ()),
    "reboot.node": ("device_reboot", None, ("device_list",)),
}

WRITES = {"ASUSROUTER_ENABLE_WRITES": "true"}
ALL = {**WRITES, "ASUSROUTER_ENABLE_DISRUPTIVE": "true"}


def template(action: WriteAction) -> tuple[str, str | None, tuple[str, ...]]:
    return action.mode, action.service, tuple(sorted({*action.params, *action.fixed}))


def problems_with(mcp: MCPServer, name: str) -> list[str]:
    """What a registered write tool gets wrong about its own declaration."""
    tool = mcp._tool_manager.get_tool(name)
    assert tool is not None, name
    out = []
    if not tool.title:
        out.append("no title")
    if tool.annotations is None or tool.annotations.read_only_hint is not False:
        out.append("not annotated as a write")
    spec = tier_of(tool.fn)
    if spec is None or spec.tier == "read":
        out.append("no tier, or the read tier")
    if "confirm_token" not in tool.parameters["properties"] or "confirm_token" in tool.parameters.get("required", []):
        out.append("no optional confirm_token")
    if tool.output_schema is None or not {"status", "changes", "effect"} <= set(
        tool.output_schema.get("properties", {})
    ):
        out.append("does not return a WritePayload")
    return out


async def test_the_write_tools_are_listed_after_the_read_tools_and_only_with_their_flags():
    async def names(env):
        async with Client(server.build_server(load_config(env))) as c:
            return tuple(t.name for t in (await c.list_tools()).tools)

    assert await names({}) == server.TOOL_ORDER
    assert await names({"ASUSROUTER_ENABLE_DISRUPTIVE": "true"}) == server.TOOL_ORDER
    assert await names(WRITES) == (*server.TOOL_ORDER, *(t for t in WRITE_TOOLS if t not in DISRUPTIVE_TOOLS))
    assert await names(ALL) == (*server.TOOL_ORDER, *WRITE_TOOLS)


def test_every_module_in_the_package_is_registered():
    files = {p.stem for p in (SRC / "write_tools").glob("*.py")} - {"__init__"}
    assert files == set(write_tools.MODULES) and len(write_tools.MODULES) == len(set(write_tools.MODULES))


def test_the_templates_are_the_pinned_ones():
    actions = [action for module in write_tools.load() for action in module.ACTIONS]
    assert {a.name: template(a) for a in actions} == TEMPLATES
    assert len(actions) == len(TEMPLATES)


def test_a_module_is_disruptive_as_a_whole_or_not_at_all():
    # The flag decides about the module, so a module that mixed the two would lose its everyday action without it.
    for module in write_tools.load():
        assert len({a.disruptive for a in module.ACTIONS}) == 1, module


def test_every_write_tool_declares_itself_as_one():
    mcp = server.build_server(load_config(ALL))
    assert {name: problems_with(mcp, name) for name in WRITE_TOOLS} == {name: [] for name in WRITE_TOOLS}


def test_the_declaration_check_would_catch_a_careless_tool(probe):
    good = server.build_server(load_config(ALL))
    assert problems_with(good, writeprobe.TOOL) == [] and problems_with(good, writeprobe.JOLT_TOOL) == []
    bad = MCPServer("bad")

    @bad.tool(name="careless", annotations=READ_ONLY)
    @tier("read")
    async def careless(confirm_token: str) -> dict[str, str]:
        return {}

    assert len(problems_with(bad, "careless")) == 5


def test_every_write_tool_has_a_contract_snapshot():
    mcp = server.build_server(load_config(ALL))
    for name in WRITE_TOOLS:
        assert_schema_snapshot(name, server=mcp)
    known = {f"{name}.schema.json" for name in (*server.TOOL_ORDER, *WRITE_TOOLS)}
    assert {p.name for p in Path(SNAPSHOTS).glob("*.schema.json")} == known


def test_the_readme_has_a_row_and_a_section_for_each_write_tool():
    section = README.read_text(encoding="utf-8").split("\n## Write tools\n", 1)[1].split("\n## ", 1)[0]
    rows = re.findall(r"^\| `(asusrouter_\w+)` \|[^|]+\| (\S+) \| (yes|no) \|$", section, re.M)
    mcp = server.build_server(load_config(ALL))
    tiers = {name: tier_of(mcp._tool_manager.get_tool(name).fn).tier for name in WRITE_TOOLS}
    assert len(rows) == len(WRITE_TOOLS)
    assert {name: shown for name, shown, _ in rows} == {
        name: f"`{level}`" if isinstance(level, str) else "varies" for name, level in tiers.items()
    }
    assert {name for name, _, reboot in rows if reboot == "yes"} == set(DISRUPTIVE_TOOLS)
    assert re.findall(r"^### (asusrouter_\w+)$", section, re.M) == list(WRITE_TOOLS)


def test_a_write_payload_keeps_the_fields_a_caller_acts_on(probe):
    schema = server.build_server(load_config(WRITES))._tool_manager.get_tool(writeprobe.TOOL).output_schema
    always = {"system", "generated_at", "stale", "status", "message", "current", "changes", "effect", "request"}
    assert set(schema["required"]) == always
    assert {"confirm_token", "expires_in_seconds", "router_needs_seconds"} <= set(schema["properties"])
    assert schema["properties"]["status"]["enum"] == [
        "preview",
        "no_change",
        "state_changed",
        "applied",
        "not_applied",
        "unconfirmed",
    ]


def test_enabled_leaves_out_a_disruptive_module(monkeypatch):
    everyday = SimpleNamespace(ACTIONS=(writeprobe.SET,))
    monkeypatch.setattr(write_tools, "load", lambda: [everyday, writeprobe.JOLT_MODULE])
    assert write_tools.enabled(load_config({})) == []
    assert write_tools.enabled(load_config({"ASUSROUTER_ENABLE_DISRUPTIVE": "true"})) == []
    assert write_tools.enabled(load_config(WRITES)) == [everyday]
    assert write_tools.enabled(load_config(ALL)) == [everyday, writeprobe.JOLT_MODULE]
