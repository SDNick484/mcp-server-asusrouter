"""Server wiring: the context, the envelope and error helpers every read tool shares, the fixed registration
order, the lifespan, and the contract snapshot helper."""

from __future__ import annotations

import datetime
import json
from dataclasses import replace

import pytest
from mcp import Client
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from typing_extensions import TypedDict

from asusrouter_mcp import reads
from asusrouter_mcp.cache import Freshness
from asusrouter_mcp.config import load_config
from asusrouter_mcp.context import AppContext, make_context, require_data
from asusrouter_mcp.data import RouterData
from asusrouter_mcp.errors import NotConfigured, Unreachable
from asusrouter_mcp.reads.common import envelope, run_read, tool_error
from asusrouter_mcp.server import TOOL_ORDER, build_server

from .contract import assert_schema_snapshot, render
from .simdata import CFG

pytestmark = pytest.mark.anyio

FULL = {
    "ASUSROUTER_HOST": "router.example.com",
    "ASUSROUTER_USERNAME": "admin",
    "ASUSROUTER_PASSWORD": "s3cret-pw",
    "ASUSROUTER_TLS_SHA256": "ab" * 32,
}


# --- context ---------------------------------------------------------------------------------------------------


def test_unconfigured_context_has_no_data_and_names_the_variables():
    ctx = make_context(load_config({}))
    assert ctx.data is None
    with pytest.raises(NotConfigured) as info:
        require_data(ctx)
    assert "ASUSROUTER_HOST" in str(info.value)
    assert info.value.code == "not_configured"


def test_configured_context_has_data_and_touches_nothing_yet():
    ctx = make_context(load_config(FULL))
    assert isinstance(ctx.data, RouterData)
    assert require_data(ctx) is ctx.data
    assert ctx.data.client.state.logged_in is False


def test_a_problem_outside_the_router_settings_does_not_disable_the_data():
    ctx = make_context(replace(load_config(FULL), problems=("MCP_HTTP_PORT",)))
    assert ctx.data is not None


# --- envelope and errors ---------------------------------------------------------------------------------------

NOW = datetime.datetime(2026, 12, 3, 12, 0, 5, tzinfo=datetime.UTC)


def test_fresh_envelope_carries_only_the_three_fields():
    env = envelope(CFG, Freshness(False, 12.5, None), now=NOW)
    assert env == {"system": "default", "generated_at": "2026-12-03T12:00:05Z", "stale": False}


def test_stale_envelope_says_how_old_and_why():
    env = envelope(replace(CFG, system_label="upstairs"), Freshness(True, 61.04, "unreachable"), now=NOW)
    assert env == {
        "system": "upstairs",
        "generated_at": "2026-12-03T12:00:05Z",
        "stale": True,
        "age_seconds": 61.0,
        "stale_reason": "unreachable",
    }


def test_envelope_timestamp_is_utc_iso8601_by_default():
    stamp = envelope(CFG, Freshness(False, 0.0, None))["generated_at"]
    parsed = datetime.datetime.fromisoformat(stamp)
    assert parsed.utcoffset() == datetime.timedelta(0) and stamp.endswith("Z")


def test_tool_error_is_one_line_with_the_code():
    err = tool_error(Unreachable("The router\nis not answering."))
    assert isinstance(err, ToolError)
    assert str(err) == "unreachable: The router is not answering."


async def test_run_read_maps_router_errors_to_tool_errors():
    ctx = make_context(load_config(FULL))

    async def build(data: RouterData) -> dict[str, str]:
        raise Unreachable()

    with pytest.raises(ToolError) as info:
        await run_read(ctx, build)
    assert str(info.value).startswith("unreachable: ")


async def test_run_read_without_config_is_not_configured():
    async def build(data: RouterData) -> dict[str, str]:
        raise AssertionError("never called")

    with pytest.raises(ToolError) as info:
        await run_read(make_context(load_config({})), build)
    assert str(info.value).startswith("not_configured: ") and "ASUSROUTER_HOST" in str(info.value)


async def test_run_read_returns_what_build_returns():
    ctx = make_context(load_config(FULL))

    async def build(data: RouterData) -> dict[str, str]:
        assert data is ctx.data
        return {"ok": "yes"}

    assert await run_read(ctx, build) == {"ok": "yes"}


# --- registration ----------------------------------------------------------------------------------------------


def test_tool_order_is_the_plans():
    assert TOOL_ORDER == (
        "asusrouter_get_status",
        "asusrouter_list_clients",
        "asusrouter_get_topology",
        "asusrouter_get_wan",
        "asusrouter_get_wifi",
        "asusrouter_get_firmware",
    )


def test_build_server_registers_the_six_modules_in_fixed_order(monkeypatch):
    calls = []
    for name in ("status", "clients", "topology", "wan", "wifi", "firmware"):
        module = getattr(reads, name)
        monkeypatch.setattr(module, "register", lambda mcp, ctx, name=name: calls.append((name, ctx)))
    ctx = make_context(load_config({}))
    build_server(ctx.config, context=ctx)
    assert [name for name, _ in calls] == ["status", "clients", "topology", "wan", "wifi", "firmware"]
    assert all(seen is ctx for _, seen in calls)


async def test_server_lists_six_tool_names_in_order():
    """Whichever read tools exist so far are listed in the fixed order, status first. (Task 10's PR asserts all
    six by name.)"""
    async with Client(build_server(load_config({}))) as c:
        names = [t.name for t in (await c.list_tools()).tools]
    assert names[0] == "asusrouter_get_status"
    assert names == [n for n in TOOL_ORDER if n in names]


async def test_lifespan_logs_out_on_shutdown(sim_router):
    sim = await sim_router("healthy")
    ctx = AppContext(CFG, sim.data)
    await sim.data.fetch("wan")  # logged in now
    async with Client(build_server(CFG, context=ctx)):
        pass
    assert sim.router.endpoints[-1] == "Logout.asp"


async def test_lifespan_without_config_has_nothing_to_close():
    async with Client(build_server(load_config({}))) as c:
        assert (await c.list_tools()).tools


# --- the contract snapshot helper ------------------------------------------------------------------------------
def test_a_snapshot_leaves_out_titles_but_not_a_field_called_title():
    field = {"type": "string"}
    untitled = {
        "type": "object",
        "properties": {"title": field, "properties": {"type": "object", "properties": {"title": field}}},
        "$defs": {"title": {"anyOf": [field, {"type": "null"}]}},
    }
    titled = {
        "title": "Example",
        "type": "object",
        "properties": {
            "title": {**field, "title": "Title"},
            "properties": {
                "type": "object",
                "title": "Properties",
                "properties": {"title": {**field, "title": "Title"}},
            },
        },
        "$defs": {"title": {"title": "T", "anyOf": [{**field, "title": "S"}, {"type": "null"}]}},
    }
    assert json.loads(render(titled)) == json.loads(render(untitled)) == untitled


class _Payload(TypedDict):
    count: int


def _server() -> MCPServer:
    mcp = MCPServer("snapshot-test")

    @mcp.tool()
    def asusrouter_example() -> _Payload:
        return {"count": 1}

    return mcp


def test_snapshot_missing_fails_with_the_way_to_make_it(tmp_path, monkeypatch):
    monkeypatch.delenv("UPDATE_SNAPSHOTS", raising=False)
    with pytest.raises(AssertionError, match="UPDATE_SNAPSHOTS=1"):
        assert_schema_snapshot("asusrouter_example", server=_server(), directory=tmp_path)


def test_snapshot_update_writes_then_matches(tmp_path, monkeypatch):
    monkeypatch.setenv("UPDATE_SNAPSHOTS", "1")
    assert_schema_snapshot("asusrouter_example", server=_server(), directory=tmp_path)
    written = (tmp_path / "asusrouter_example.schema.json").read_text()
    assert '"count"' in written and written.endswith("}\n")
    monkeypatch.delenv("UPDATE_SNAPSHOTS")
    assert_schema_snapshot("asusrouter_example", server=_server(), directory=tmp_path)


async def test_snapshot_difference_fails_and_works_from_async_tests(tmp_path, monkeypatch):
    monkeypatch.delenv("UPDATE_SNAPSHOTS", raising=False)
    (tmp_path / "asusrouter_example.schema.json").write_text('{"type": "object"}\n')
    with pytest.raises(AssertionError, match="differs"):
        assert_schema_snapshot("asusrouter_example", server=_server(), directory=tmp_path)


def test_snapshot_of_an_unknown_tool_fails(tmp_path):
    with pytest.raises(AssertionError, match="not among the listed tools"):
        assert_schema_snapshot("asusrouter_nope", server=_server(), directory=tmp_path)
