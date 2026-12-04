"""``asusrouter_get_wifi`` (``reads/wifi.py``): radios and guest networks from the fake router's fixtures, with the
router's own fields standing in for the library's wrong labels, and never a key or password."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

import pytest
from mcp import Client

from asusrouter_mcp.allowlist import SECRET_KEY
from asusrouter_mcp.context import AppContext
from asusrouter_mcp.errors import Unreachable
from asusrouter_mcp.reads.wifi import build_wifi
from asusrouter_mcp.server import build_server

from .contract import assert_schema_snapshot
from .fixtureset import bundle, read_fixture
from .simdata import CFG

pytestmark = pytest.mark.anyio


def crafted_hook_wlan(**edits: str | None) -> dict[str, str]:
    """The ``sources`` argument for ``sim_router``: the healthy ``hook_wlan`` answer with ``edits`` applied (a value
    of ``None`` removes the key, as a router without it would)."""
    values: dict[str, Any] = json.loads(read_fixture("healthy", "hook_wlan.json").lstrip("﻿"))
    for key, value in edits.items():
        if value is None:
            values.pop(key, None)
        else:
            values[key] = value
    return {"hook_wlan": json.dumps(values)}


def keys_of(value: Any) -> set[str]:
    """Every dict key anywhere in ``value``."""
    if isinstance(value, Mapping):
        return set(value) | {k for v in value.values() for k in keys_of(v)}
    if isinstance(value, list):
        return {k for v in value for k in keys_of(v)}
    return set()


def router_clients_on(set_name: str, prefix: str) -> int:
    """Clients attached to the router itself (the first node) over connection keys ``2G_*``, ``5G_*``, ``6G_*``."""
    onboarding = bundle(set_name).onboarding
    router_mac = str(onboarding["nodes"][0]["mac"]).upper()
    return sum(len(macs) for key, macs in onboarding["attached"][router_mac].items() if key.startswith(prefix))


# --- the healthy fixture ----------------------------------------------------------------------------------------


async def test_third_radio_is_6ghz(healthy):
    payload = await build_wifi(healthy, CFG)
    assert [r["band"] for r in payload["radios"]] == ["2.4GHz", "5GHz", "6GHz"]


async def test_radio_rows_from_the_router_fields(healthy):
    radios = (await build_wifi(healthy, CFG))["radios"]
    assert [r["interface"] for r in radios] == ["ra0", "rai0", "rax0"]
    assert [r["enabled"] for r in radios] == [True, True, True]
    assert [r["channel"] for r in radios] == [6, 149, None]  # wl2_channel is 0: set to auto
    assert [r["width"] for r in radios] == ["2", "1", "1"]  # the router's own codes, not translated
    assert [r["security"] for r in radios] == ["psk2sae", "psk2sae", "sae"]
    assert [r["ssid"] for r in radios] == ["example-ssid-9"] * 3
    assert [r["hidden"] for r in radios] == [True, True, True]  # the AiMesh backhaul network is hidden


async def test_the_fronthaul_name_comes_from_the_router_not_the_radio(healthy):
    radios = (await build_wifi(healthy, CFG))["radios"]
    assert [r["fronthaul_ssid"] for r in radios] == ["example-ssid-1", "example-ssid-4", "example-ssid-6"]


async def test_client_counts_are_the_routers_own_per_band(healthy):
    radios = (await build_wifi(healthy, CFG))["radios"]
    assert [r["clients"] for r in radios] == [router_clients_on("healthy", p) for p in ("2G", "5G", "6G")]
    assert all(r["clients"] > 0 for r in radios)


async def test_guest_networks_are_the_slots_that_are_not_the_main_network(healthy):
    guests = (await build_wifi(healthy, CFG))["guest_networks"]
    # Slot 1 on every radio carries the main fronthaul SSID (the router's ap*_ssid_fh), so it is not a guest network.
    assert [(g["band"], g["index"]) for g in guests] == [
        ("2.4GHz", 2),
        ("2.4GHz", 3),
        ("5GHz", 2),
        ("5GHz", 3),
        ("6GHz", 2),
        ("6GHz", 3),
    ]
    assert not {"example-ssid-1", "example-ssid-4", "example-ssid-6"} & {g["ssid"] for g in guests}


async def test_guest_rows_report_what_the_router_says(healthy):
    guests = {(g["band"], g["index"]): g for g in (await build_wifi(healthy, CFG))["guest_networks"]}
    on = guests[("2.4GHz", 2)]
    assert on == {
        "index": 2,
        "band": "2.4GHz",
        "enabled": True,
        "ssid": "example-ssid-2",
        "lan_access": False,
        "expires": None,
    }
    assert guests[("5GHz", 2)]["enabled"] is True and guests[("5GHz", 2)]["ssid"] == "example-ssid-2"
    assert guests[("2.4GHz", 3)]["enabled"] is False
    assert guests[("6GHz", 2)]["enabled"] is False  # wl2.2 is switched off


async def test_a_guest_network_with_lan_access_and_an_expiry(sim_router):
    sim = await sim_router("healthy", sources=crafted_hook_wlan(**{"wl1.2_lanaccess": "on", "wl1.2_expire": "3600"}))
    guests = {(g["band"], g["index"]): g for g in (await build_wifi(sim.data, CFG))["guest_networks"]}
    assert guests[("5GHz", 2)]["lan_access"] is True
    assert guests[("5GHz", 2)]["expires"] == 3600
    assert guests[("2.4GHz", 2)]["expires"] is None  # 0 means no expiry


async def test_a_router_without_aimesh_fronthaul_fields_lists_slot_one_as_a_guest(sim_router):
    """Nothing says slot 1 is the main network, so it is a guest slot like any other (a classic ASUSWRT router)."""
    onboarding = read_fixture("healthy", "onboarding.txt")
    for field in ("ap2g_ssid_fh", "ap5g_ssid_fh", "ap6g_ssid_fh"):
        onboarding = onboarding.replace(f'"{field}":"', f'"{field}_gone":"')
    sim = await sim_router("healthy", sources={"onboarding": onboarding})
    payload = await build_wifi(sim.data, CFG)
    assert {(g["band"], g["index"]) for g in payload["guest_networks"]} >= {("2.4GHz", 1), ("5GHz", 1), ("6GHz", 1)}
    assert [r["fronthaul_ssid"] for r in payload["radios"]] == [None, None, None]


async def test_the_stale_node_fixture_reads_the_same_radios(stale):
    payload = await build_wifi(stale, CFG)
    assert [r["band"] for r in payload["radios"]] == ["2.4GHz", "5GHz", "6GHz"]
    assert len(payload["guest_networks"]) == 6


# --- Review Focus 4: fewer radios --------------------------------------------------------------------------------


async def test_missing_radio_omitted(sim_router):
    sim = await sim_router("healthy", sources=crafted_hook_wlan(wl2_nband=""))
    payload = await build_wifi(sim.data, CFG)
    assert [r["band"] for r in payload["radios"]] == ["2.4GHz", "5GHz"]
    assert [r["interface"] for r in payload["radios"]] == ["ra0", "rai0"]
    assert {g["band"] for g in payload["guest_networks"]} == {"2.4GHz", "5GHz"}  # the omitted radio's slots go too


async def test_a_two_radio_router_with_no_third_radio_keys_at_all(sim_router):
    gone = {k: None for k in json.loads(read_fixture("healthy", "hook_wlan.json")) if k.startswith("wl2")}
    sim = await sim_router("healthy", sources=crafted_hook_wlan(wl_ifnames="ra0 rai0", **gone))
    payload = await build_wifi(sim.data, CFG)
    assert [r["band"] for r in payload["radios"]] == ["2.4GHz", "5GHz"]
    assert {g["band"] for g in payload["guest_networks"]} == {"2.4GHz", "5GHz"}


async def test_band_is_never_guessed_from_the_interface_or_its_index(sim_router):
    """The radio in unit 2 says nband 1 here: it is 5 GHz whatever its index or name suggests, and a band the
    router does not name stays unnamed."""
    sim = await sim_router("healthy", sources=crafted_hook_wlan(wl0_nband="1", wl1_nband="2", wl2_nband="8"))
    radios = (await build_wifi(sim.data, CFG))["radios"]
    assert [(r["interface"], r["band"]) for r in radios] == [("ra0", "5GHz"), ("rai0", "2.4GHz"), ("rax0", None)]


async def test_a_radio_with_no_interface_name_has_none(sim_router):
    sim = await sim_router("healthy", sources=crafted_hook_wlan(wl_ifnames="ra0 rai0"))
    assert [r["interface"] for r in (await build_wifi(sim.data, CFG))["radios"]] == ["ra0", "rai0", None]


async def test_two_radios_on_one_band_have_no_per_radio_client_count(sim_router):
    """The router counts clients per band, so a second radio on the band cannot be told apart: unknown."""
    sim = await sim_router(
        "healthy",
        sources=crafted_hook_wlan(wl3_nband="1", wl3_ssid="example-ssid-9", wl_ifnames="ra0 rai0 rax0 rai1"),
    )
    radios = (await build_wifi(sim.data, CFG))["radios"]
    assert [r["band"] for r in radios] == ["2.4GHz", "5GHz", "6GHz", "5GHz"]
    assert [r["clients"] is None for r in radios] == [False, True, False, True]


async def test_fields_the_router_does_not_report_are_none(sim_router):
    """The fixtures lack some keys (see test_data.ABSENT_ON_TEST_HARDWARE): each reads as not reported."""
    gone = {k: None for k in ("wl1_radio", "wl1_closed", "wl1_channel", "wl1_bw", "wl1_auth_mode_x", "wl1_ssid")}
    sim = await sim_router("healthy", sources=crafted_hook_wlan(**gone))
    radio = (await build_wifi(sim.data, CFG))["radios"][1]
    assert radio["band"] == "5GHz"
    assert {k: radio[k] for k in ("enabled", "hidden", "channel", "width", "security", "ssid")} == dict.fromkeys(
        ("enabled", "hidden", "channel", "width", "security", "ssid")
    )


async def test_a_router_with_no_nodes_in_onboarding_has_no_client_counts(sim_router):
    empty = "get_cfg_clientlist = [[]][0];\nget_allclientlist = [{}][0];\n"
    sim = await sim_router("healthy", sources={"onboarding": empty})
    payload = await build_wifi(sim.data, CFG)
    assert [r["clients"] for r in payload["radios"]] == [None, None, None]
    assert [r["fronthaul_ssid"] for r in payload["radios"]] == [None, None, None]


# --- secrets ----------------------------------------------------------------------------------------------------


async def test_no_secret_anywhere(healthy):
    payload = await build_wifi(healthy, CFG)
    assert not {k for k in keys_of(payload) if SECRET_KEY.search(k)}


async def test_a_key_the_router_volunteers_never_reaches_the_payload(sim_router):
    sentinel = "sentinel-value-12345"
    extras = {"wl0_wpa_psk": sentinel, "wl0.2_wpa_psk": sentinel, "wl1_radius_key": sentinel, "wl0.2_key": sentinel}
    sim = await sim_router("healthy", sources=crafted_hook_wlan(**extras))
    payload = await build_wifi(sim.data, CFG)
    assert sentinel not in json.dumps(payload)
    assert not {k for k in keys_of(payload) if SECRET_KEY.search(k)}


def test_the_payload_has_no_field_named_for_a_secret():
    from asusrouter_mcp.reads import wifi

    names = (
        set(wifi.WifiPayload.__annotations__) | set(wifi.RadioRow.__annotations__) | set(wifi.GuestRow.__annotations__)
    )
    assert not {n for n in names if SECRET_KEY.search(n)}


# --- the envelope, staleness, and the tool -----------------------------------------------------------------------


async def test_envelope_is_present_and_fresh(healthy):
    payload = await build_wifi(healthy, CFG)
    assert payload["system"] == "default"
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", payload["generated_at"])
    assert payload["stale"] is False
    assert "age_seconds" not in payload and "stale_reason" not in payload


async def test_router_gone_serves_the_last_answer_marked_stale(sim_router):
    sim = await sim_router("healthy")
    first = await build_wifi(sim.data, CFG)
    sim.clock.advance(301)  # past the wifi group's 5 minute TTL
    await sim.router.stop()
    payload = await build_wifi(sim.data, CFG)
    assert payload["stale"] is True and payload["stale_reason"] == "unreachable" and payload["age_seconds"] == 301.0
    assert payload["radios"] == first["radios"] and payload["guest_networks"] == first["guest_networks"]


async def test_router_gone_with_nothing_cached_raises_a_typed_error(sim_router):
    sim = await sim_router("healthy")
    await sim.router.stop()
    with pytest.raises(Unreachable):
        await build_wifi(sim.data, CFG)


async def test_the_tool_answers_with_structured_content(sim_router):
    sim = await sim_router("healthy")
    mcp = build_server(CFG, context=AppContext(CFG, sim.data))
    async with Client(mcp) as client:
        tool = {t.name: t for t in (await client.list_tools()).tools}["asusrouter_get_wifi"]
        result = await client.call_tool("asusrouter_get_wifi", {})
    assert tool.title == "Get Wi-Fi settings"
    assert tool.annotations is not None and tool.annotations.read_only_hint is True
    assert not result.is_error
    content = result.structured_content
    assert content is not None and [r["band"] for r in content["radios"]] == ["2.4GHz", "5GHz", "6GHz"]
    assert {"system", "generated_at", "stale"} <= set(content)
    assert not {k for k in keys_of(content) if SECRET_KEY.search(k)}


async def test_the_tool_unconfigured_is_a_not_configured_error():
    from asusrouter_mcp.config import load_config

    mcp = build_server(load_config({}))
    async with Client(mcp) as client:
        result = await client.call_tool("asusrouter_get_wifi", {})
    assert result.is_error
    text = "".join(getattr(c, "text", "") for c in result.content)
    assert "not_configured:" in text and "ASUSROUTER_HOST" in text


def test_output_schema_snapshot():
    assert_schema_snapshot("asusrouter_get_wifi")
