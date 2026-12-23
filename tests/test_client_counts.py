"""One definition of an online client: ``asusrouter_get_status``, ``asusrouter_get_topology``, and
``asusrouter_list_clients`` give the same number, split the same way (``derive.place_clients``).

The definition is the one the web UI's Network Map showed on hardware (``HARDWARE_VALIDATION.md`` step 9): the client's
own record says it is online, and it is not an AiMesh node.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

import pytest

from asusrouter_mcp.derive import count_clients, place_clients
from asusrouter_mcp.reads.clients import build_clients
from asusrouter_mcp.reads.status import build_status
from asusrouter_mcp.reads.topology import build_topology

from .fixtureset import SETS, read_fixture
from .simdata import CFG

pytestmark = pytest.mark.anyio

ROUTER = "AA:BB:CC:00:00:01"
NODE = "AA:BB:CC:00:00:02"
UNLISTED = "AA:BB:CC:00:00:99"
A, B = "AA:BB:CC:00:00:10", "AA:BB:CC:00:00:11"
BANDS = ("2.4GHz", "5GHz", "6GHz")


def split(rows: list[dict[str, Any]]) -> dict[str, Any]:
    bands = Counter(r["band"] for r in rows)
    return {
        "wired": sum(r["connection"] == "wired" for r in rows),
        "wireless": {band: bands[band] for band in BANDS},
    }


def onboarding(attached: dict[str, dict[str, list[str]]]) -> dict[str, Any]:
    return {"nodes": [{"mac": ROUTER}, {"mac": NODE}], "attached": attached}


# --- the three tools agree ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("profile", "online"), [("healthy", 52), ("stale_node", 53)])
async def test_the_three_tools_agree(sim_router, profile, online):
    data = (await sim_router(profile)).data
    listed: Any = await build_clients(data, CFG)
    status: Any = (await build_status(data, CFG))["clients"]
    topology: Any = await build_topology(data, CFG)

    assert listed["count"] == status["online"] == online
    assert sum(n["client_counts"]["total"] for n in topology["nodes"]) == online
    assert topology["clients_on_no_listed_node"] == 0
    assert {k: status[k] for k in ("wired", "wireless")} == split(listed["clients"])
    for node in topology["nodes"]:
        under = [r for r in listed["clients"] if r["node_mac"] == node["mac"]]
        assert node["client_counts"] == {**split(under), "total": len(under)}


async def test_a_client_on_a_node_the_list_does_not_name_is_counted_apart(sim_router):
    """A node just removed or mid-rejoin has no row to be counted in, so the topology says how many are missing."""
    lines = read_fixture("healthy", "onboarding.txt").split("\n")
    at = next(i for i, line in enumerate(lines) if line.startswith("get_allclientlist = "))
    attached = json.loads(lines[at].split(" = ", 1)[1].removesuffix(";").removesuffix("[0]"))[0]
    moved = next(iter(attached[ROUTER]["6G_1"]))
    attached[UNLISTED] = {"6G_1": {moved: attached[ROUTER]["6G_1"].pop(moved)}}
    lines[at] = "get_allclientlist = " + json.dumps([attached]) + "[0];"
    data = (await sim_router("healthy", sources={"onboarding": "\n".join(lines)})).data

    topology: Any = await build_topology(data, CFG)
    status: Any = await build_status(data, CFG)
    assert topology["clients_on_no_listed_node"] == 1
    assert sum(n["client_counts"]["total"] for n in topology["nodes"]) + 1 == status["clients"]["online"] == 52


@pytest.mark.parametrize("body", ["<html><script>httpApi.hookGet()</script></html>", "no data here"])
@pytest.mark.parametrize("profile", SETS)
async def test_an_unreadable_client_list_leaves_the_counts_unknown_and_the_rest_working(sim_router, profile, body):
    """Status and topology say more than client counts, so firmware whose client page cannot be parsed costs them only
    the counts: unknown, never 0."""
    data = (await sim_router(profile, sources={"update_clients": body})).data
    status: Any = await build_status(data, CFG)
    assert status["status"] == "ok" and status["model"] == "ZenWiFi BT8" and status["clients"] is None
    topology: Any = await build_topology(data, CFG)
    assert [n["client_counts"] for n in topology["nodes"]] == [None, None]
    assert topology["clients_on_no_listed_node"] is None
    assert topology["nodes"][1]["state"] == ("online" if profile == "healthy" else "stale")


# --- the definition -------------------------------------------------------------------------------------------------


def test_an_aimesh_node_is_not_a_client():
    placed = place_clients(onboarding({ROUTER: {"wired_mac": [NODE]}}), {NODE: {"isOnline": "1", "isWL": "0"}})
    assert placed == []


def test_a_record_that_says_offline_beats_being_listed_under_a_node():
    (one,) = place_clients(onboarding({NODE: {"5G_2": [A]}}), {A: {"isOnline": "0", "isWL": "2"}})
    assert one.online is False and one.node_mac is None and one.band is None
    assert count_clients([one])["online"] == 0


@pytest.mark.parametrize("key", ["wired_mac", "5G_1"])
def test_a_mac_with_no_record_is_neither_online_nor_offline_and_is_not_counted(key):
    (one,) = place_clients(onboarding({ROUTER: {key: [A]}}), {})
    assert one.online is None and one.node_mac == ROUTER
    assert count_clients([one])["online"] == 0


def test_an_online_wired_client_in_no_node_list_is_on_the_router():
    (one,) = place_clients(onboarding({}), {A: {"isOnline": "1", "isWL": "0"}})
    assert one.online is True and one.node_mac == ROUTER and one.connection == "wired"


def test_a_client_listed_twice_counts_once_where_its_record_puts_it():
    attached = {ROUTER: {"wired_mac": [A, B]}, NODE: {"2G_2": [A, B]}}
    records = {
        A: {"isOnline": "1", "isWL": "1", "amesh_papMac": NODE},
        B: {"isOnline": "1", "isWL": "0", "amesh_papMac": ROUTER},
    }
    placed = place_clients(onboarding(attached), records)
    assert [(p.mac, p.node_mac, p.connection) for p in placed] == [(A, NODE, "wireless"), (B, ROUTER, "wired")]
    assert count_clients(placed) == {"online": 2, "wired": 1, "wireless": {"2.4GHz": 1, "5GHz": 0, "6GHz": 0}}


def test_a_client_whose_band_is_not_reported_counts_in_the_total_only():
    placed = place_clients(onboarding({}), {A: {"isOnline": "1", "isWL": "2", "amesh_papMac": ROUTER}})
    assert count_clients(placed) == {"online": 1, "wired": 0, "wireless": {"2.4GHz": 0, "5GHz": 0, "6GHz": 0}}
