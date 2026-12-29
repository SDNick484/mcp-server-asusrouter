"""A write tool that exists only in the tests: it proves the framework (``writes.py``), and shows how a module under
``write_tools/`` is written. The router setting it changes, ``probe_val``, is made up, and so are its services."""

from __future__ import annotations

from types import SimpleNamespace

from mcp.server import MCPServer

from asusrouter_mcp.context import AppContext
from asusrouter_mcp.remote import tier
from asusrouter_mcp.tools import ACT_IDEMPOTENT, DESTRUCTIVE
from asusrouter_mcp.writes import Change, ConfirmToken, FreshReader, Plan, WriteAction, WritePayload, run_write

TOOL = "asusrouter_set_probe"
SET = WriteAction(
    name="probe.set",
    service="start_probe",
    params={"probe_val": r"[01]"},
    fixed={"probe_note": "0"},
    reads=("probe_val",),
)
ACTIONS = (SET,)


async def plan_probe(fresh: FreshReader, on: bool) -> Plan:
    value = (await fresh.nvram("probe_val"))["probe_val"]
    current = {"probe": {"0": "off", "1": "on"}.get(value, "unknown")}
    wanted = "1" if on else "0"
    if value == wanted:
        return Plan(current)
    return Plan(
        current,
        SET,
        {"probe_val": wanted},
        [Change("probe", current["probe"], "on" if on else "off")],
        "The probe lights up. Nothing else changes." if on else "The probe goes dark. Nothing else changes.",
    )


def register(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name=TOOL, title="Set the probe", annotations=ACT_IDEMPOTENT)
    @tier("everyday")
    async def asusrouter_set_probe(on: bool, confirm_token: ConfirmToken = None) -> WritePayload:
        """Turn the probe on or off."""
        return await run_write(
            ctx, tool=TOOL, args={"on": on}, plan=lambda fresh: plan_probe(fresh, on), confirm_token=confirm_token
        )


# A disruptive one: a mode without a service, no state to compare, and nothing to read back.
JOLT_TOOL = "asusrouter_jolt_probe"
JOLT = WriteAction(
    name="probe.jolt",
    service=None,
    mode="probe_jolt",
    params={"probe_list": r"([0-9A-F]{2}:){5}[0-9A-F]{2}"},
    disruptive=True,
    read_back=(),
)


async def plan_jolt(fresh: FreshReader, mac: str) -> Plan:
    return Plan({"target": mac}, JOLT, {"probe_list": mac}, [Change("probe", "running", "jolted")], "It drops out.")


def _register_jolt(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name=JOLT_TOOL, title="Jolt the probe", annotations=DESTRUCTIVE)
    @tier("power-off")
    async def asusrouter_jolt_probe(mac: str, confirm_token: ConfirmToken = None) -> WritePayload:
        """Jolt the probe."""
        return await run_write(
            ctx,
            tool=JOLT_TOOL,
            args={"mac": mac},
            plan=lambda fresh: plan_jolt(fresh, mac),
            confirm_token=confirm_token,
        )


JOLT_MODULE = SimpleNamespace(ACTIONS=(JOLT,), register=_register_jolt)
