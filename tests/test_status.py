"""``asusrouter_get_status`` (``reads/status.py``): the not-configured answer, and the status built from the fake
router serving the ``healthy`` and ``stale_node`` fixture sets."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from mcp import Client

from asusrouter_mcp.config import load_config
from asusrouter_mcp.context import AppContext
from asusrouter_mcp.data import GROUP_SOURCES
from asusrouter_mcp.reads.status import build_status
from asusrouter_mcp.reads.wan import build_wan
from asusrouter_mcp.server import build_server

from .contract import assert_schema_snapshot
from .fixtureset import read_fixture
from .simdata import CFG, CFG_INSECURE

pytestmark = pytest.mark.anyio

FULL = {
    "ASUSROUTER_HOST": "router.example.com",
    "ASUSROUTER_USERNAME": "admin",
    "ASUSROUTER_PASSWORD": "s3cret-pw",
    "ASUSROUTER_TLS_SHA256": "ab" * 32,
}


def hook_wan(**changes) -> str:
    """The healthy fixture's ``hook_wan`` answer with ``changes`` applied (a value of ``None`` removes the key)."""
    body = json.loads(read_fixture("healthy", "hook_wan.json").lstrip("\ufeff"))
    for key, value in changes.items():
        if value is None:
            body.pop(key, None)
        else:
            body[key] = value
    return json.dumps(body)


def codes(payload) -> set[str]:
    return {w["code"] for w in payload["warnings"]}


# --- not configured (a normal result: CI's smoke tests rely on it) ---------------------------------------------


async def test_status_tool_not_configured_names_the_variables():
    mcp = build_server(load_config({}))
    async with Client(mcp) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
        tool = tools["asusrouter_get_status"]
        assert tool.annotations is not None and tool.annotations.read_only_hint is True
        result = await c.call_tool("asusrouter_get_status", {})
    # Not an error result: scripts/smoke_stdio.py and deploy/alpine/smoke-test.sh rely on it.
    assert not result.is_error
    status = result.structured_content
    assert status is not None and status["status"] == "not_configured"
    assert set(status["problems"]) >= {"ASUSROUTER_HOST", "ASUSROUTER_USERNAME", "ASUSROUTER_PASSWORD"}
    for name in status["problems"]:
        assert name in status["hint"]
    assert {"system", "generated_at", "stale"} <= set(status)
    assert "model" not in status  # nothing of the router's is claimed


async def test_status_tool_not_configured_with_only_a_missing_pin():
    env = {k: v for k, v in FULL.items() if k != "ASUSROUTER_TLS_SHA256"}
    async with Client(build_server(load_config(env))) as c:
        status = (await c.call_tool("asusrouter_get_status", {})).structured_content
    assert status is not None and status["status"] == "not_configured"
    assert status["problems"] == ["ASUSROUTER_TLS_SHA256"]
    assert "router.example.com" not in json.dumps(status) and "s3cret-pw" not in json.dumps(status)


# --- the contract ------------------------------------------------------------------------------------------------


def test_status_output_schema_snapshot():
    assert_schema_snapshot("asusrouter_get_status")


# --- built from the fixtures -------------------------------------------------------------------------------------


async def test_status_healthy_facts(healthy):
    status = await build_status(healthy, CFG)
    assert status["status"] == "ok" and status["problems"] == []
    assert status["system"] == "default" and status["generated_at"].endswith("Z") and status["stale"] is False
    assert status["model"] == "ZenWiFi BT8"
    assert status["firmware"] == "3.0.0.6.102_58601-gbeaed27_514-g99923_M7EE"
    assert status["uptime_seconds"] == 2898477
    assert status["ram_percent"] == 57.5  # 603000 of 1048576 KiB
    assert status["cpu_percent"] == pytest.approx(31.0, abs=0.05)  # since boot, from the running totals
    assert status["wan_up"] is True
    assert status["nodes"] == {"online": 1, "stale": 0, "offline": 0}  # the router is not a node
    assert status["capabilities"] and status["limitations"]


async def test_status_healthy_client_counts(healthy):
    clients = (await build_status(healthy, CFG))["clients"]
    # 47 distinct MACs under the router and its node, minus the node itself; the client the router lists as
    # wired and also wireless on the node counts once, as wireless (15 wired + 31 wireless).
    assert clients["online"] == 46
    assert clients["wired"] == 15
    assert clients["wireless"] == {"2.4GHz": 24, "5GHz": 6, "6GHz": 1}
    assert clients["online"] == clients["wired"] + sum(clients["wireless"].values())


async def test_status_no_node_warning_on_healthy(healthy):
    assert not {"stale_node", "node_offline", "wan_down", "insecure_http", "data_stale"} & codes(
        await build_status(healthy, CFG)
    )


async def test_status_healthy_warns_about_the_node_firmware_update(healthy):
    warnings = (await build_status(healthy, CFG))["warnings"]
    updates = [w for w in warnings if w["code"] == "firmware_update"]
    assert len(updates) == 1 and "node-1" in updates[0]["message"] and "3.0.0.6.102_58396" in updates[0]["message"]


async def test_status_warns_stale_node_on_stale_fixture(stale):
    status = await build_status(stale, CFG)
    assert status["nodes"] == {"online": 0, "stale": 1, "offline": 0}
    assert "stale_node" in codes(status) and "node_offline" not in codes(status)
    message = next(w["message"] for w in status["warnings"] if w["code"] == "stale_node")
    assert "node-1" in message and "port_link_up" in message and "clients_attached" in message
    assert "firmware_update" not in codes(status)  # the stuck node reports no newer firmware


async def test_status_stale_fixture_is_still_ok(stale):
    assert (await build_status(stale, CFG))["status"] == "ok"


async def test_status_offline_node_without_signs_of_life(sim_router):
    """A node the router reports offline, with no port link and no attached clients, is offline, never stale."""
    sim = await sim_router("stale_node")
    data, _ = await sim.data.fetch("topology")
    bare = {**data["onboarding"], "attached": {}}
    ports = {mac: {p: {**f, "is_on": "0"} for p, f in per.items()} for mac, per in data["port_status"].items()}
    status = await _status_with(sim.data, "topology", onboarding=bare, port_status=ports)
    assert status["nodes"] == {"online": 0, "stale": 0, "offline": 1}
    assert "node_offline" in codes(status) and "stale_node" not in codes(status)


async def _status_with(data, group, **overrides):
    """``build_status`` over ``data`` with some of ``group``'s sources replaced by crafted ones."""
    real = data.fetch

    async def fetch(wanted):
        out, fresh = await real(wanted)
        return ({**out, **overrides} if wanted == group else out), fresh

    data.fetch = fetch
    return await build_status(data, CFG)


async def test_status_lists_insecure_http_warning(healthy):
    assert "insecure_http" in codes(await build_status(healthy, CFG_INSECURE))
    assert "insecure_http" not in codes(await build_status(healthy, CFG))


async def test_status_hides_wan_addresses_limitation(healthy):
    limits = (await build_status(healthy, CFG))["limitations"]
    assert any("ASUSROUTER_SHOW_WAN_ADDRESSES" in text for text in limits)
    shown = await build_status(healthy, replace(CFG, show_wan_addresses=True))
    assert not any("ASUSROUTER_SHOW_WAN_ADDRESSES" in text for text in shown["limitations"])
    assert "wan_addresses" in shown["capabilities"]


async def test_status_never_carries_wan_addresses_or_secrets(healthy):
    text = json.dumps(await build_status(healthy, CFG))
    assert "203.0.113." not in text and "sim-password" not in text


async def test_status_wan_down(sim_router):
    sim = await sim_router("healthy", sources={"hook_wan": hook_wan(link_internet="1")})
    status = await build_status(sim.data, CFG)
    assert status["wan_up"] is False and "wan_down" in codes(status)


async def test_status_wan_unknown_is_not_down(sim_router):
    sim = await sim_router("healthy")
    status = await _status_with(
        sim.data, "status", devicemap={"sys": {"uptimeStr": "x"}}, hook_wan={"get_wan_unit": "0"}
    )
    assert status["wan_up"] is None and "wan_down" not in codes(status)
    assert status["uptime_seconds"] is None


# The same cases as test_wan.INTERNET_CASES, plus a missing unit: status and WAN give one answer (ASSUMPTION AR-017).
AGREEMENT_CASES = [
    {},
    {"wan0_state_t": "3"},  # the stale flag: link_internet 2 while the unit is disconnected
    {"wan0_state_t": "1"},
    {"wan0_sbstate_t": "2"},
    {"wan0_auxstate_t": "1"},
    {"wan0_auxstate_t": "2"},
    {"wan0_state_t": "99"},
    {"wan0_state_t": None},
    {"link_internet": "1"},
    {"link_internet": None},
    {"link_internet": None, "wan0_state_t": "3"},
    {"get_wan_unit": None},
]


@pytest.mark.parametrize("changes", AGREEMENT_CASES)
async def test_status_agrees_with_the_wan_tool(sim_router, changes):
    sources = {"hook_wan": hook_wan(**changes)}
    sim = await sim_router("healthy", sources=sources)
    assert (await build_status(sim.data, CFG))["wan_up"] is (await build_wan(sim.data, CFG))["internet_up"]


@pytest.mark.parametrize("changes", [{"wan0_state_t": "3"}, {"wan0_sbstate_t": "2"}, {"wan0_auxstate_t": "1"}])
async def test_status_warns_wan_down_on_the_stale_flag(sim_router, changes):
    sim = await sim_router("healthy", sources={"hook_wan": hook_wan(**changes)})
    status = await build_status(sim.data, CFG)
    assert status["wan_up"] is False and "wan_down" in codes(status)


async def test_status_wan_unit_not_reported_keeps_the_old_answer(sim_router):
    sim = await sim_router("healthy", sources={"hook_wan": hook_wan(wan0_state_t=None)})
    assert (await build_status(sim.data, CFG))["wan_up"] is True


def test_status_group_reads_hook_wan():
    # The unit's own state lives in hook_wan. The source is cached by name, so a fresh answer costs no new request.
    assert "hook_wan" in GROUP_SOURCES["status"]


async def test_status_missing_hook_answers_are_unknown_not_guessed(sim_router):
    sim = await sim_router("healthy")
    status = await _status_with(sim.data, "status", hook_main={}, hook_identity={})
    assert status["cpu_percent"] is None and status["ram_percent"] is None
    assert status["model"] == "ZenWiFi BT8"  # the node list still names it
    assert status["firmware"] == "3.0.0.6.102_58601-gbeaed27_514-g99923_M7EE"


async def test_status_serves_stale_data_with_a_warning(sim_router, clock):
    sim = await sim_router("healthy")
    await build_status(sim.data, CFG)
    await sim.router.stop()
    clock.advance(7200)  # past every TTL
    status = await build_status(sim.data, CFG)
    assert status["stale"] is True and status["status"] == "ok"
    assert "data_stale" in codes(status)
    assert status["model"] == "ZenWiFi BT8"


# --- through the server ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("profile", ["healthy", "stale_node"])
async def test_status_tool_configured_answers_ok_and_never_echoes_secrets(sim_router, profile):
    sim = await sim_router(profile)
    ctx = AppContext(CFG, sim.data)
    async with Client(build_server(CFG, context=ctx)) as c:
        result = await c.call_tool("asusrouter_get_status", {})
    assert not result.is_error
    status = result.structured_content
    assert status is not None and status["status"] == "ok" and status["problems"] == []
    assert "hint" not in status
    assert ("stale_node" in {w["code"] for w in status["warnings"]}) == (profile == "stale_node")
    assert "sim-password" not in repr(result)
