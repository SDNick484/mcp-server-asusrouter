"""The data layer: which sources make up each group, that every request is on the allowlist, and that
``RouterData.fetch`` returns parsed, cached data from the fake router (never a real one)."""

from __future__ import annotations

import json
import re
from typing import get_args

import pytest

from asusrouter_mcp.allowlist import READ_NVRAM_KEYS, build_hook, check_request
from asusrouter_mcp.data import FALLBACK_SOURCES, GROUP_SOURCES, SOURCES, TTL, Group
from asusrouter_mcp.errors import ParseFailed

from .fixtureset import ALL_SETS, HOOK_FALLBACK, SETS, read_fixture

pytestmark = pytest.mark.anyio

GROUPS: tuple[Group, ...] = get_args(Group)


def test_groups_and_ttls_are_the_spec_table():
    """Spec section 5.4."""
    assert set(GROUPS) == {"clients", "status", "wan", "topology", "wifi", "firmware"}
    assert dict(TTL) == {"clients": 30, "status": 30, "wan": 30, "topology": 60, "wifi": 300, "firmware": 3600}


def test_group_sources_follow_the_spec():
    assert GROUP_SOURCES["clients"] == ("onboarding", "update_clients")
    assert set(GROUP_SOURCES["status"]) >= {"hook_main", "devicemap", "onboarding"}
    assert set(GROUP_SOURCES["wan"]) == {"hook_wan", "devicemap"}
    assert set(GROUP_SOURCES["topology"]) >= {"onboarding", "port_status"}
    assert set(GROUP_SOURCES["wifi"]) == {"hook_wlan", "onboarding"}
    assert set(GROUP_SOURCES["firmware"]) == {"firmware", "onboarding"}
    assert set(GROUP_SOURCES) == set(GROUPS)


def test_every_source_is_used_and_every_used_source_exists():
    used = {name for names in GROUP_SOURCES.values() for name in names}
    # A fallback source belongs to no group: it is read only in place of the source it stands in for.
    assert dict(FALLBACK_SOURCES) == {"update_clients": "hook_clients"}
    assert set(FALLBACK_SOURCES) <= used and not set(FALLBACK_SOURCES.values()) & used
    assert used | set(FALLBACK_SOURCES.values()) == set(SOURCES)


@pytest.mark.parametrize("name", sorted(SOURCES))
def test_every_source_request_is_on_the_allowlist(name):
    source = SOURCES[name]
    if isinstance(source.request, tuple):
        assert source.endpoint == "appGet.cgi"
        build_hook(source.request)  # raises NotAllowed otherwise
    else:
        check_request(source.endpoint)


def test_port_status_asks_for_every_node():
    assert dict(SOURCES["port_status"].request) == {"node_mac": "all"}


def _nvram_keys(name: str) -> set[str]:
    request = SOURCES[name].request
    assert isinstance(request, tuple)
    return {argument for function, argument in request if function == "nvram_get"}


def test_every_allowlisted_nvram_key_is_requested_by_exactly_one_hook_source():
    """The three nvram sources split the allowlist between them: nothing allowlisted is left unread, nothing is
    read twice, and nothing off the allowlist is asked for."""
    parts = [_nvram_keys(name) for name in ("hook_identity", "hook_wan", "hook_wlan")]
    assert set().union(*parts) == READ_NVRAM_KEYS
    assert sum(len(p) for p in parts) == len(READ_NVRAM_KEYS)
    assert _nvram_keys("hook_main") == set()


# Allowlisted nvram keys the phase 0 captures do not hold, so the fixtures cannot either. The sim answers without
# them, as a router would without a key it does not know; a read module must treat each as "not reported".
#   - wl3*: the captured BT8 has three radios, so there is no fourth (wl3_nband itself is captured, empty).
#   - wl{n}.{m}_{bw,channel,chanspec,nband}: a guest network runs on its radio's channel and width; the captures
#     asked for these per radio only.
#   - wl{n}_{bss_enabled,expire,lanaccess}: guest network settings; the captures asked for them per guest only.
#   - wan{n}_xproto: on the library's WAN map, but not in the captures.
_ABSENT_PATTERNS = (
    r"wl3(\.\d)?_.*",
    r"wl[0-2]\.[1-3]_(bw|channel|chanspec|nband)",
    r"wl[0-2]_(bss_enabled|expire|lanaccess)",
    r"wan[01]_xproto",
)
ABSENT_ON_TEST_HARDWARE = frozenset(
    k for k in READ_NVRAM_KEYS if any(re.fullmatch(p, k) for p in _ABSENT_PATTERNS) and k != "wl3_nband"
)


@pytest.mark.parametrize("set_name", SETS)
def test_every_allowlisted_nvram_key_present_in_fixtures(set_name):
    present: set[str] = set()
    for name in ("hook_identity.json", "hook_wan.json", "hook_wlan.json"):
        present |= set(json.loads(read_fixture(set_name, name).lstrip("﻿")))
    assert READ_NVRAM_KEYS - present == ABSENT_ON_TEST_HARDWARE
    assert not ABSENT_ON_TEST_HARDWARE & present  # the documented set is exact, not a blanket excuse


async def test_fetch_clients_group_uses_two_sources(sim_router):
    sim = await sim_router("healthy")
    data, fresh = await sim.data.fetch("clients")
    assert set(data) == {"onboarding", "update_clients"}
    assert not fresh.stale
    assert data["update_clients"] and data["onboarding"]["nodes"]


@pytest.mark.parametrize("profile", ALL_SETS)
@pytest.mark.parametrize("group", GROUPS)
async def test_every_group_fetches_from_both_profiles(sim_router, profile, group):
    sim = await sim_router(profile)
    data, fresh = await sim.data.fetch(group)
    assert set(data) == set(GROUP_SOURCES[group])
    assert all(isinstance(value, dict) for value in data.values())
    assert not fresh.stale


# --- the client list from the hook, when the page is a stub (ASSUMPTION AR-016) ---------------------------------------

CLIENT_HOOK = "hook=get_clientlist()"


def sent(sim, since: int = 0) -> list[str]:
    """What the fake router was asked, login left out: the endpoint, with the hook call for the client list hook."""
    return [
        f"{r.endpoint}?{r.payload}" if r.payload == CLIENT_HOOK else r.endpoint
        for r in sim.router.requests[since:]
        if r.endpoint != "login.cgi"
    ]


@pytest.mark.parametrize("profile", SETS)
async def test_a_page_with_data_costs_exactly_the_requests_it_always_did(sim_router, profile):
    """The hook is never asked while the page carries data: not on the first read, and not on a refresh."""
    sim = await sim_router(profile)
    for group in GROUPS:
        await sim.data.fetch(group)
    assert sent(sim) == [
        "ajax_onboarding.asp",
        "update_clients.asp",
        "appGet.cgi",  # hook_main, hook_identity, and hook_wan
        "appGet.cgi",
        "appGet.cgi",
        "ajax_status.xml",
        "get_port_status.cgi",
        "appGet.cgi",  # hook_wlan
        "detect_firmware.asp",
    ]
    assert not [r for r in sim.router.requests if "clientlist" in r.payload]
    asked = len(sim.router.requests)
    sim.clock.advance(31)
    await sim.data.fetch("clients")
    assert sent(sim, asked) == ["ajax_onboarding.asp", "update_clients.asp"]


async def test_a_stub_page_falls_back_to_the_hook_once_and_later_reads_skip_the_page(sim_router):
    sim = await sim_router(HOOK_FALLBACK)
    data, fresh = await sim.data.fetch("clients")
    assert not fresh.stale and set(data) == {"onboarding", "update_clients"}  # under the name the tools read
    expected, _ = await (await sim_router("healthy")).data.fetch("clients")
    assert data == expected
    assert sent(sim) == ["ajax_onboarding.asp", "update_clients.asp", f"appGet.cgi?{CLIENT_HOOK}"]

    for _ in range(2):
        asked = len(sim.router.requests)
        sim.clock.advance(31)
        again, fresh = await sim.data.fetch("clients")
        assert again == expected and not fresh.stale
        assert sent(sim, asked) == ["ajax_onboarding.asp", f"appGet.cgi?{CLIENT_HOOK}"]


async def test_the_router_gone_after_a_fallback_serves_the_last_good_clients(sim_router):
    sim = await sim_router(HOOK_FALLBACK)
    first, _ = await sim.data.fetch("clients")
    sim.clock.advance(31)
    await sim.router.stop()
    data, fresh = await sim.data.fetch("clients")
    assert data == first
    assert fresh.stale and fresh.stale_reason == "unreachable" and fresh.age_seconds == 31.0


async def test_a_hook_that_stops_answering_with_clients_serves_the_last_good_ones(sim_router):
    sim = await sim_router(HOOK_FALLBACK)
    first, _ = await sim.data.fetch("clients")
    sim.router.responses[f"appGet.cgi?{CLIENT_HOOK}"] = "{}"
    sim.clock.advance(31)
    data, fresh = await sim.data.fetch("clients")
    assert data == first and fresh.stale and fresh.stale_reason == "parse_failed"


async def test_a_stub_with_no_client_list_in_the_hook_is_a_parse_failure_of_the_hook(sim_router):
    sim = await sim_router(HOOK_FALLBACK, sources={"hook_clients": "{}"})
    for _ in range(2):  # the stub is remembered although the hook failed: the second read asks the hook only
        with pytest.raises(ParseFailed) as e:
            await sim.data.fetch("clients")
        assert e.value.detail == {"endpoint": "appGet.cgi"}
    assert sent(sim).count("update_clients.asp") == 1 and sent(sim).count(f"appGet.cgi?{CLIENT_HOOK}") == 2


async def test_a_broken_client_page_is_not_a_reason_to_ask_the_hook(sim_router):
    sim = await sim_router(HOOK_FALLBACK, sources={"update_clients": "originData = {"})
    with pytest.raises(ParseFailed) as e:
        await sim.data.fetch("clients")
    assert e.value.detail == {"endpoint": "update_clients.asp"}
    assert sent(sim) == ["ajax_onboarding.asp", "update_clients.asp"]


async def test_a_source_shared_by_groups_is_read_once_within_its_ttl(sim_router):
    sim = await sim_router("healthy")
    await sim.data.fetch("clients")
    await sim.data.fetch("topology")
    await sim.data.fetch("firmware")
    assert sim.router.endpoints.count("ajax_onboarding.asp") == 1


async def test_each_group_judges_age_by_its_own_ttl(sim_router):
    sim = await sim_router("healthy")
    await sim.data.fetch("topology")
    sim.clock.advance(45)
    await sim.data.fetch("topology")  # 60 s TTL: nothing read again
    assert sim.router.endpoints.count("ajax_onboarding.asp") == 1
    await sim.data.fetch("clients")  # 30 s TTL: onboarding is too old for clients
    assert sim.router.endpoints.count("ajax_onboarding.asp") == 2


async def test_router_gone_serves_stale_with_reason_and_age(sim_router):
    sim = await sim_router("healthy")
    first, _ = await sim.data.fetch("clients")
    sim.clock.advance(31)
    await sim.router.stop()
    data, fresh = await sim.data.fetch("clients")
    assert data == first
    assert fresh.stale and fresh.stale_reason == "unreachable" and fresh.age_seconds == 31.0


async def test_router_gone_without_previous_data_raises(sim_router):
    from asusrouter_mcp.errors import Unreachable

    sim = await sim_router("healthy")
    await sim.router.stop()
    with pytest.raises(Unreachable):
        await sim.data.fetch("wan")


async def test_returned_data_is_a_copy(sim_router):
    """A read module that changes what it was given cannot change what the next call sees."""
    sim = await sim_router("healthy")
    data, _ = await sim.data.fetch("clients")
    data["onboarding"]["nodes"].clear()
    data.clear()
    again, _ = await sim.data.fetch("clients")
    assert again["onboarding"]["nodes"]


async def test_no_secret_reaches_the_data(sim_router):
    from asusrouter_mcp.allowlist import SECRET_KEY

    sim = await sim_router("healthy")
    for group in GROUPS:
        data, _ = await sim.data.fetch(group)
        keys = re.findall(r'"([^"]+)":', json.dumps(data))
        assert not [k for k in keys if SECRET_KEY.search(k)]


async def test_close_logs_out(sim_router):
    sim = await sim_router("healthy")
    await sim.data.fetch("wan")
    await sim.data.close()
    assert sim.router.endpoints[-1] == "Logout.asp"
