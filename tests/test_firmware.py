"""``asusrouter_get_firmware`` (``reads/firmware.py``): per node, the current version and whether an update is
available. Runs ``build_firmware`` against the fake router serving the ``healthy`` and ``stale_node`` fixtures."""

from __future__ import annotations

import json

import pytest
from mcp import Client

from asusrouter_mcp.allowlist import SECRET_KEY
from asusrouter_mcp.context import AppContext
from asusrouter_mcp.reads.firmware import build_firmware
from asusrouter_mcp.server import build_server

from .contract import assert_schema_snapshot
from .simdata import CFG

pytestmark = pytest.mark.anyio

ROUTER = "AA:BB:CC:00:00:01"
NODE = "AA:BB:CC:00:00:02"


def by_mac(payload):
    return {n["mac"]: n for n in payload["nodes"]}


def onboarding_text(*nodes: dict) -> str:
    return "get_cfg_clientlist = " + json.dumps([list(nodes)]) + ";"


async def test_firmware_per_node(healthy):
    payload = await build_firmware(healthy, CFG)
    assert len(payload["nodes"]) == 2
    assert [n["mac"] for n in payload["nodes"]] == [ROUTER, NODE]  # router first
    router = by_mac(payload)[ROUTER]
    assert router["model"] == "ZenWiFi BT8"
    assert router["current"] == "3.0.0.6.102_58601-gbeaed27_514-g99923_M7EE"


async def test_envelope_fields_present(healthy):
    payload = await build_firmware(healthy, CFG)
    assert payload["system"] == "default"
    assert payload["stale"] is False
    assert payload["generated_at"].endswith("Z")


async def test_no_update_means_latest_none(healthy):
    router = by_mac(await build_firmware(healthy, CFG))[ROUTER]
    assert router["update_available"] is False
    assert router["latest"] is None


async def test_online_node_with_newer_firmware_names_it(healthy):
    node = by_mac(await build_firmware(healthy, CFG))[NODE]
    assert node["model"] == "ZenWiFi BD5"
    assert node["current"] == "3.0.0.6.102_58395-g61d1716_553-g86403_Q7PA"
    assert node["update_available"] is True
    assert node["latest"] == "3.0.0.6.102_58396-g6c64ce0_553-g86403"


async def test_stale_node_update_state_is_unknown_not_false(stale):
    # ASSUMPTION AR-007: a node the router reports offline stops reporting newfwver, so an empty one says nothing.
    payload = await build_firmware(stale, CFG)
    node = by_mac(payload)[NODE]
    assert node["update_available"] is None and node["latest"] is None
    assert node["current"]  # what the router last knew is still reported
    assert by_mac(payload)[ROUTER]["update_available"] is False


async def test_last_check_state_from_the_routers_flag(healthy):
    assert (await build_firmware(healthy, CFG))["last_check_state"] == "no_update"


@pytest.mark.parametrize(
    ("flag", "update", "expected"),
    [("0", "1", "no_update"), ("1", "1", "update_available"), ("2", "1", "update_required"), ("0", "0", "checking")],
)
async def test_last_check_state_values(sim_router, flag, update, expected):
    text = f"webs_state_update = '{update}';\nwebs_state_flag = '{flag}';\nwebs_state_info = '';\n"
    sim = await sim_router("healthy", sources={"firmware": text})
    assert (await build_firmware(sim.data, CFG))["last_check_state"] == expected


async def test_last_check_state_unknown_flag_is_none(sim_router):
    sim = await sim_router("healthy", sources={"firmware": "webs_state_update = '1';\nwebs_state_flag = '';\n"})
    assert (await build_firmware(sim.data, CFG))["last_check_state"] is None


async def test_router_flag_signals_update_when_its_own_newfwver_is_empty(sim_router):
    # ASSUMPTION AR-007: the two sources agree; if they ever do not, the router is reported as having an update.
    text = "webs_state_update = '1';\nwebs_state_flag = '1';\nwebs_state_info = '3006_102_59000-gabc';\n"
    sim = await sim_router("healthy", sources={"firmware": text})
    router = by_mac(await build_firmware(sim.data, CFG))[ROUTER]
    assert router["update_available"] is True
    assert router["latest"] == "3006_102_59000-gabc"


async def test_missing_fields_are_none_not_invented(sim_router):
    onboarding = onboarding_text({"mac": ROUTER, "online": "1"}, {"mac": NODE.lower()})
    sim = await sim_router("healthy", sources={"onboarding": onboarding})
    payload = await build_firmware(sim.data, CFG)
    router, node = payload["nodes"]
    assert router == {
        "mac": ROUTER,
        "label": None,
        "model": None,
        "current": None,
        "update_available": False,
        "latest": None,
    }
    assert node["mac"] == NODE  # upper-cased
    assert node["update_available"] is None  # no "online" field at all: the router did not say


async def test_model_falls_back_to_model_name(sim_router):
    onboarding = onboarding_text({"mac": ROUTER, "online": "1", "model_name": "ZenWiFi_BT8", "alias": "den"})
    sim = await sim_router("healthy", sources={"onboarding": onboarding})
    row = (await build_firmware(sim.data, CFG))["nodes"][0]
    assert row["model"] == "ZenWiFi_BT8" and row["label"] == "den"


async def test_never_requests_a_check(sim_router):
    sim = await sim_router("healthy")
    await build_firmware(sim.data, CFG)
    assert sorted(set(sim.router.endpoints) - {"login.cgi"}) == ["ajax_onboarding.asp", "detect_firmware.asp"]


async def test_stale_data_is_flagged(sim_router, clock):
    sim = await sim_router("healthy")
    await build_firmware(sim.data, CFG)
    await sim.router.stop()
    clock.advance(4000)  # past the one hour TTL: the refresh fails, the last answer is served
    payload = await build_firmware(sim.data, CFG)
    assert payload["stale"] is True and payload["stale_reason"] == "unreachable" and payload["age_seconds"] >= 4000
    assert len(payload["nodes"]) == 2


async def test_no_secret_anywhere(healthy):
    payload = await build_firmware(healthy, CFG)
    keys = set(payload) | {key for node in payload["nodes"] for key in node}
    assert not [k for k in keys if SECRET_KEY.search(k)]


async def test_tool_not_configured_is_an_error_naming_the_variables():
    from asusrouter_mcp.config import load_config

    async with Client(build_server(load_config({}))) as c:
        result = await c.call_tool("asusrouter_get_firmware", {})
    assert result.is_error
    text = result.content[0].text  # type: ignore[union-attr]
    assert "not_configured: " in text and "ASUSROUTER_HOST" in text


async def test_tool_through_the_server(sim_router):
    sim = await sim_router("healthy")
    server = build_server(CFG, context=AppContext(CFG, sim.data))
    async with Client(server) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
        tool = tools["asusrouter_get_firmware"]
        assert tool.annotations is not None and tool.annotations.read_only_hint is True
        assert tool.title
        result = await c.call_tool("asusrouter_get_firmware", {})
    assert not result.is_error
    assert len(result.structured_content["nodes"]) == 2


def test_output_schema_snapshot():
    assert_schema_snapshot("asusrouter_get_firmware")
