"""``asusrouter_get_wan`` (``reads/wan.py``): link and internet state, connection type, WAN unit, uptime, and the
WAN addresses only when ``ASUSROUTER_SHOW_WAN_ADDRESSES=true``. Every read here goes through the fake router."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import Any

import pytest
from mcp import Client

from asusrouter_mcp.context import AppContext
from asusrouter_mcp.reads.wan import build_wan
from asusrouter_mcp.server import build_server

from .contract import assert_schema_snapshot
from .fixtureset import read_fixture
from .simdata import CFG, CFG_SHOW

ENVELOPE = {"system", "generated_at", "stale"}
ALWAYS = ENVELOPE | {
    "link_up",
    "internet_up",
    "connection_type",
    "wan_unit",
    "uptime_seconds",
    "address_present",
    "state",
    "stop_reason",
    "no_physical_link",
}
ADDRESSES = {"ip", "gateway", "dns"}


def hook_wan(set_name: str = "healthy", **changes: Any) -> str:
    """The fixture's ``hook_wan`` answer with ``changes`` applied (a value of ``None`` removes the key)."""
    body = json.loads(read_fixture(set_name, "hook_wan.json").lstrip("\ufeff"))
    for key, value in changes.items():
        if value is None:
            body.pop(key, None)
        else:
            body[key] = value
    return json.dumps(body)


def devicemap_without(*names: str, set_name: str = "healthy") -> str:
    """The fixture's devicemap with every line mentioning one of ``names`` removed."""
    lines = read_fixture(set_name, "devicemap.xml").splitlines()
    return "\n".join(line for line in lines if not any(name in line for name in names))


# --- what the healthy and stale_node captures say ------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize("profile", ["healthy", "stale_node"])
async def test_wan_up_on_both_fixtures(sim_router, profile):
    sim = await sim_router(profile)
    payload = await build_wan(sim.data, CFG)
    assert set(payload) == ALWAYS
    assert payload["link_up"] is True
    assert payload["internet_up"] is True
    assert payload["connection_type"] == "dhcp"
    assert payload["wan_unit"] == 0
    assert payload["address_present"] is True
    assert payload["state"] == "connected"
    assert payload["stop_reason"] == "none"
    assert payload["no_physical_link"] is False


@pytest.mark.anyio
async def test_wan_envelope_present(healthy):
    payload = await build_wan(healthy, CFG)
    assert payload["system"] == "default"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", payload["generated_at"])
    assert payload["stale"] is False
    assert "age_seconds" not in payload and "stale_reason" not in payload


@pytest.mark.anyio
async def test_wan_uptime_is_seconds_since_boot_from_the_devicemap(healthy, stale):
    assert (await build_wan(healthy, CFG))["uptime_seconds"] == 2898477
    assert (await build_wan(stale, CFG))["uptime_seconds"] == 2892999


# --- addresses (spec section 8: hidden unless ASUSROUTER_SHOW_WAN_ADDRESSES=true) --------------------------------


@pytest.mark.anyio
async def test_wan_addresses_hidden_by_default(healthy):
    payload = await build_wan(healthy, CFG)
    assert not ADDRESSES & set(payload)
    assert payload["address_present"] is True
    assert "203.0.113." not in json.dumps(payload)  # no address in any field, not only the three named ones


@pytest.mark.anyio
async def test_wan_addresses_shown_with_flag(healthy):
    payload = await build_wan(healthy, CFG_SHOW)
    assert payload["ip"].startswith("203.0.113.")
    assert payload["gateway"] == "203.0.113.3"
    assert payload["dns"] == ["203.0.113.2", "203.0.113.1"]
    assert payload["address_present"] is True


@pytest.mark.anyio
async def test_wan_never_carries_the_ddns_hostname(healthy):
    # The hostname is WAN identity too (spec section 8); the payload has no field for it, flag or not.
    assert "router.example.com" not in json.dumps(await build_wan(healthy, CFG_SHOW))


@pytest.mark.anyio
async def test_wan_down_has_no_address_and_the_flag_adds_nothing(sim_router):
    down = hook_wan(
        link_internet="0",
        link_wan="0",
        wan0_state_t="0",
        wan0_ipaddr="0.0.0.0",
        wan0_gateway="0.0.0.0",
        wan0_dns="",
    )
    sim = await sim_router("healthy", sources={"hook_wan": down})
    hidden = await build_wan(sim.data, CFG)
    assert (hidden["link_up"], hidden["internet_up"], hidden["address_present"]) == (False, False, False)
    shown = await build_wan(sim.data, CFG_SHOW)
    assert shown["address_present"] is False
    assert not ADDRESSES & set(shown)  # nothing to show, so the keys are absent rather than "0.0.0.0" or ""


@pytest.mark.anyio
async def test_wan_link_up_but_no_internet(sim_router):
    sim = await sim_router("healthy", sources={"hook_wan": hook_wan(link_internet="1")})
    payload = await build_wan(sim.data, CFG)
    assert payload["link_up"] is True and payload["internet_up"] is False


# --- unit selection, connection type, and what the router does not report -------------------------------------


@pytest.mark.anyio
async def test_wan_reads_the_unit_in_use(sim_router):
    unit1 = hook_wan(
        get_wan_unit=1,
        link_wan="0",
        link_wan1="1",
        wan1_proto="pppoe",
        wan1_ipaddr="203.0.113.9",
        wan1_gateway="203.0.113.8",
        wan1_dns="203.0.113.7",
    )
    sim = await sim_router("healthy", sources={"hook_wan": unit1})
    payload = await build_wan(sim.data, CFG_SHOW)
    assert payload["wan_unit"] == 1
    assert payload["link_up"] is True
    assert payload["connection_type"] == "pppoe"
    assert (payload["ip"], payload["gateway"], payload["dns"]) == ("203.0.113.9", "203.0.113.8", ["203.0.113.7"])


@pytest.mark.anyio
async def test_wan_unit_falls_back_to_the_devicemap(sim_router):
    sim = await sim_router("healthy", sources={"hook_wan": hook_wan(get_wan_unit=None)})
    assert (await build_wan(sim.data, CFG))["wan_unit"] == 0


@pytest.mark.anyio
async def test_wan_unit_unknown_means_unit_fields_are_not_guessed(sim_router):
    sources = {"hook_wan": hook_wan(get_wan_unit=None), "devicemap": devicemap_without("active_wan_unit")}
    sim = await sim_router("healthy", sources=sources)
    payload = await build_wan(sim.data, CFG_SHOW)
    assert payload["wan_unit"] is None
    assert payload["link_up"] is None and payload["connection_type"] is None and payload["address_present"] is None
    assert not ADDRESSES & set(payload)
    assert payload["internet_up"] is True  # link_internet is not per unit


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("dhcp", "dhcp"),
        ("DHCP", "dhcp"),
        ("static", "static"),
        ("manual", "static"),  # the library reads manual as static
        ("pppoe", "pppoe"),
        ("pptp", "pptp"),
        ("l2tp", "unknown"),  # a value this server has not seen: unknown, never a guess
        ("", "unknown"),
    ],
)
async def test_wan_connection_type(sim_router, raw, expected):
    sim = await sim_router("healthy", sources={"hook_wan": hook_wan(wan0_proto=raw)})
    assert (await build_wan(sim.data, CFG))["connection_type"] == expected


@pytest.mark.anyio
async def test_wan_xproto_is_not_reported_and_proto_missing_is_null(healthy, sim_router):
    # wan{0,1}_xproto is allowlisted but absent from the captures (test_data.ABSENT_ON_TEST_HARDWARE): not used.
    sim = await sim_router("healthy", sources={"hook_wan": hook_wan(wan0_proto=None)})
    assert (await build_wan(sim.data, CFG))["connection_type"] is None


@pytest.mark.anyio
async def test_wan_missing_state_keys_are_null_not_false(sim_router):
    sources = {
        "hook_wan": hook_wan(link_internet=None, link_wan=None),
        "devicemap": devicemap_without("link_internet", "uptimeStr"),
    }
    sim = await sim_router("healthy", sources=sources)
    payload = await build_wan(sim.data, CFG)
    assert payload["link_up"] is None
    assert payload["internet_up"] is None
    assert payload["uptime_seconds"] is None


@pytest.mark.anyio
async def test_wan_internet_state_falls_back_to_the_devicemap(sim_router):
    sim = await sim_router("healthy", sources={"hook_wan": hook_wan(link_internet=None)})
    assert (await build_wan(sim.data, CFG))["internet_up"] is True


@pytest.mark.anyio
async def test_wan_ignores_secret_shaped_keys_in_the_answer(sim_router):
    sim = await sim_router("healthy", sources={"hook_wan": hook_wan(wan0_pppoe_passwd="hunter2", wan0_psk="hunter3")})
    text = json.dumps(await build_wan(sim.data, CFG_SHOW))
    assert "hunter" not in text


# --- the unit's own state, stop reason, and physical link (ASSUMPTION AR-017) ----------------------------


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0", "initializing"),
        ("1", "connecting"),
        ("2", "connected"),
        ("3", "disconnected"),
        ("4", "stopped"),
        ("5", "disabled"),
        ("6", "stopping"),
        ("7", "unknown"),  # outside the table: unknown, never a guess
        ("-1", "unknown"),
        ("x", "unknown"),
    ],
)
async def test_wan_state_names(sim_router, raw, expected):
    sim = await sim_router("healthy", sources={"hook_wan": hook_wan(wan0_state_t=raw)})
    assert (await build_wan(sim.data, CFG))["state"] == expected


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("0", "none"),
        ("1", "ppp_no_response"),
        ("2", "ppp_authentication_failed"),
        ("3", "dhcp_deconfigured"),
        ("4", "invalid_ip_address"),
        ("5", "manual"),
        ("6", "system_error"),
        ("7", "ip_and_gateway_conflict"),
        ("8", "meter_limit"),
        ("9", "pin_code_error"),
        ("10", "ppp_lack_of_activity"),
        ("11", "data_limit"),
        ("12", "usb_scan"),
        ("13", "unknown"),
        ("x", "unknown"),
    ],
)
async def test_wan_stop_reason_names(sim_router, raw, expected):
    sim = await sim_router("healthy", sources={"hook_wan": hook_wan(wan0_sbstate_t=raw)})
    assert (await build_wan(sim.data, CFG))["stop_reason"] == expected


@pytest.mark.anyio
@pytest.mark.parametrize(("raw", "expected"), [("0", False), ("1", True), ("2", False), ("3", None), ("x", None)])
async def test_wan_no_physical_link(sim_router, raw, expected):
    # 1 is "no physical link"; 2 (no internet activity) has a link; a number outside the table is not guessed.
    sim = await sim_router("healthy", sources={"hook_wan": hook_wan(wan0_auxstate_t=raw)})
    assert (await build_wan(sim.data, CFG))["no_physical_link"] is expected


@pytest.mark.anyio
async def test_wan_unit_fields_read_the_unit_in_use(sim_router):
    unit1 = hook_wan(get_wan_unit=1, wan1_state_t="3", wan1_sbstate_t="2", wan1_auxstate_t="1")
    payload = await build_wan((await sim_router("healthy", sources={"hook_wan": unit1})).data, CFG)
    assert (payload["state"], payload["stop_reason"], payload["no_physical_link"]) == (
        "disconnected",
        "ppp_authentication_failed",
        True,
    )


@pytest.mark.anyio
async def test_wan_unit_fields_are_null_when_the_keys_are_absent(sim_router):
    sources = {"hook_wan": hook_wan(wan0_state_t=None, wan0_sbstate_t=None, wan0_auxstate_t=None)}
    payload = await build_wan((await sim_router("healthy", sources=sources)).data, CFG)
    assert payload["state"] is None and payload["stop_reason"] is None and payload["no_physical_link"] is None
    assert payload["internet_up"] is True  # no unit state reported: the old answer stands


@pytest.mark.anyio
async def test_wan_unit_fields_are_null_when_the_unit_is_not_known(sim_router):
    sources = {"hook_wan": hook_wan(get_wan_unit=None), "devicemap": devicemap_without("active_wan_unit")}
    payload = await build_wan((await sim_router("healthy", sources=sources)).data, CFG)
    assert payload["wan_unit"] is None
    assert payload["state"] is None and payload["stop_reason"] is None and payload["no_physical_link"] is None


# (changes to the hook answer, expected internet_up): link_internet 2 unless the case says otherwise
INTERNET_CASES = [
    ({}, True),
    ({"wan0_state_t": "3"}, False),  # the stale flag: link_internet 2 while the unit is disconnected
    ({"wan0_state_t": "1"}, False),
    ({"wan0_state_t": "4"}, False),
    ({"wan0_sbstate_t": "2"}, False),  # connected state but a stop reason is set
    ({"wan0_auxstate_t": "1"}, False),  # connected state but no physical link
    ({"wan0_auxstate_t": "2"}, True),  # no internet activity is not "no physical link"
    ({"wan0_state_t": "99"}, True),  # a state outside the table says nothing: the old answer stands
    ({"wan0_sbstate_t": "99"}, True),
    ({"wan0_auxstate_t": "99"}, True),
    ({"wan0_state_t": None}, True),  # no unit state reported: the old answer stands
    ({"wan0_state_t": None, "wan0_sbstate_t": "2"}, True),
    ({"link_internet": "1"}, False),
    ({"link_internet": "1", "wan0_state_t": None}, False),
    ({"link_internet": None}, None),
    ({"link_internet": None, "wan0_state_t": "3"}, False),  # the unit is down whatever the flag says
]


@pytest.mark.anyio
@pytest.mark.parametrize(("changes", "expected"), INTERNET_CASES)
async def test_wan_internet_up_does_not_trust_link_internet_alone(sim_router, changes, expected):
    sources = {"hook_wan": hook_wan(**changes), "devicemap": devicemap_without("link_internet")}
    payload = await build_wan((await sim_router("healthy", sources=sources)).data, CFG)
    assert payload["internet_up"] is expected


@pytest.mark.anyio
async def test_wan_internet_up_reads_the_unit_in_use_not_the_other_one(sim_router):
    # unit 1 is stopped in the fixtures and not in use: it must not pull unit 0's answer down
    sim = await sim_router("healthy", sources={"hook_wan": hook_wan(wan1_state_t="3")})
    assert (await build_wan(sim.data, CFG))["internet_up"] is True


@pytest.mark.anyio
async def test_wan_new_fields_carry_no_address(sim_router):
    sim = await sim_router("healthy", sources={"hook_wan": hook_wan(wan0_state_t="3")})
    assert "203.0.113." not in json.dumps(await build_wan(sim.data, CFG))


# --- staleness ------------------------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_wan_stale_when_the_router_goes_away(sim_router):
    sim = await sim_router("healthy")
    first = await build_wan(sim.data, CFG)
    sim.clock.advance(31)
    await sim.router.stop()
    payload = await build_wan(sim.data, CFG)
    assert payload["stale"] is True
    assert payload["stale_reason"] == "unreachable"
    assert payload["age_seconds"] == 31.0
    assert {k: v for k, v in payload.items() if k in ALWAYS - ENVELOPE} == {
        k: v for k, v in first.items() if k in ALWAYS - ENVELOPE
    }


# --- the tool, through the server -------------------------------------------------------------------------------


@pytest.mark.anyio
async def test_tool_is_registered_read_only_with_a_title(healthy):
    async with Client(build_server(CFG, context=AppContext(CFG, healthy))) as c:
        tool = next(t for t in (await c.list_tools()).tools if t.name == "asusrouter_get_wan")
    assert tool.title == "Get WAN state"
    assert tool.annotations is not None
    assert tool.annotations.read_only_hint is True and tool.annotations.open_world_hint is False


@pytest.mark.anyio
async def test_tool_answers_with_the_payload(healthy):
    async with Client(build_server(CFG, context=AppContext(CFG, healthy))) as c:
        result = await c.call_tool("asusrouter_get_wan", {})
    assert not result.is_error
    assert set(result.structured_content) == ALWAYS
    assert "203.0.113." not in json.dumps(result.structured_content)


@pytest.mark.anyio
async def test_tool_shows_addresses_when_configured(healthy):
    config = replace(CFG, show_wan_addresses=True)
    async with Client(build_server(config, context=AppContext(config, healthy))) as c:
        result = await c.call_tool("asusrouter_get_wan", {})
    assert result.structured_content["ip"].startswith("203.0.113.")


@pytest.mark.anyio
async def test_tool_not_configured_names_the_variables():
    from asusrouter_mcp.config import load_config

    async with Client(build_server(load_config({}))) as c:
        result = await c.call_tool("asusrouter_get_wan", {})
    assert result.is_error
    text = result.content[0].text
    assert "not_configured:" in text and "ASUSROUTER_HOST" in text


@pytest.mark.anyio
async def test_tool_router_error_becomes_a_coded_tool_error(sim_router):
    sim = await sim_router("healthy")
    await sim.router.stop()
    async with Client(build_server(CFG, context=AppContext(CFG, sim.data))) as c:
        result = await c.call_tool("asusrouter_get_wan", {})
    assert result.is_error and "unreachable:" in result.content[0].text


def test_output_schema_snapshot():
    assert_schema_snapshot("asusrouter_get_wan")
