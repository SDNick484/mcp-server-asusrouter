"""``asusrouter_list_clients`` (``reads/clients.py``): the rows, the filters, and the odd attachments, against the
sanitised ``healthy`` and ``stale_node`` fixtures served by the fake router.

Fixture facts the tests lean on (see ``src/asusrouter_mcp/sim/fixtures``): router ``AA:BB:CC:00:00:01``, one node
``AA:BB:CC:00:00:02`` labelled ``node-1``; the guest network is slot 2 (``isGN`` ``2``, connection keys ``2G_2``);
every client's name fields are placeholders.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from mcp import Client

from asusrouter_mcp.context import AppContext
from asusrouter_mcp.derive import name_and_source
from asusrouter_mcp.reads.clients import build_clients
from asusrouter_mcp.server import build_server

from .contract import assert_schema_snapshot
from .fixtureset import read_fixture
from .simdata import CFG

pytestmark = pytest.mark.anyio

ROUTER = "AA:BB:CC:00:00:01"
NODE = "AA:BB:CC:00:00:02"
NEW_NODE = "AA:BB:CC:00:00:99"  # a node MAC the AiMesh list does not know


def rows(payload: Any) -> list[dict[str, Any]]:
    return list(payload["clients"])


async def test_payload_has_the_envelope_and_a_count(healthy):
    payload = await build_clients(healthy, CFG)
    assert payload["system"] == "default" and payload["stale"] is False and payload["generated_at"].endswith("Z")
    assert payload["count"] == len(payload["clients"]) > 0


@pytest.mark.parametrize("online", [True, None])
async def test_the_rows_are_the_same_when_the_records_come_from_the_hook(sim_router, healthy, online):
    """Firmware whose client page is a stub (ASSUMPTION AR-016): the same records through the hook, the same rows."""
    data = (await sim_router("hook_fallback")).data
    found = rows(await build_clients(data, CFG, online=online))
    assert found and found == rows(await build_clients(healthy, CFG, online=online))


async def test_every_online_client_has_a_node(healthy, stale):
    for data in (healthy, stale):
        found = rows(await build_clients(data, CFG))
        assert found and all(r["online"] and r["node_mac"] for r in found)


async def test_node_label_comes_from_the_aimesh_list(healthy):
    found = rows(await build_clients(healthy, CFG))
    labels = {r["node_mac"]: r["node_label"] for r in found}
    assert labels[NODE] == "node-1" and labels[ROUTER] == ROUTER  # the router's alias is its own MAC


async def test_client_on_unknown_node_has_null_label(sim_router):
    """Review Focus 3: a client attached to a node MAC that is not in get_cfg_clientlist (a node just removed, or
    mid-rejoin) keeps its row, with ``node_label: null`` and no crash."""
    lines = read_fixture("healthy", "onboarding.txt").split("\n")
    at = next(i for i, line in enumerate(lines) if line.startswith("get_allclientlist = "))
    attached = json.loads(lines[at].split(" = ", 1)[1].removesuffix(";").removesuffix("[0]"))[0]
    moved = next(iter(attached[ROUTER]["6G_1"]))
    attached[NEW_NODE] = {"6G_1": {moved: attached[ROUTER]["6G_1"].pop(moved)}}
    lines[at] = "get_allclientlist = " + json.dumps([attached]) + "[0];"
    sim = await sim_router("healthy", sources={"onboarding": "\n".join(lines)})

    found = {r["mac"]: r for r in rows(await build_clients(sim.data, CFG))}
    row = found[moved]
    assert row["node_mac"] == NEW_NODE and row["node_label"] is None
    assert row["band"] == "6GHz" and row["connection"] == "wireless"
    assert rows(await build_clients(sim.data, CFG, node=NEW_NODE)) == [row]  # still reachable by MAC


async def test_guest_flag_not_from_connection_suffix(healthy):
    found = rows(await build_clients(healthy, CFG))
    wireless = [r for r in found if r["connection"] == "wireless"]
    guests = [r for r in wireless if r["guest"]]
    assert guests and len(guests) < len(wireless)
    # A client on the node's 2G_2 connection that the router does not flag as a guest.
    assert any(r["node_mac"] == NODE and r["band"] == "2.4GHz" and r["guest"] is False for r in found)
    assert not any(r["guest"] for r in found if r["connection"] == "wired")


async def test_wired_and_wireless_fields(healthy):
    found = rows(await build_clients(healthy, CFG))
    wired = [r for r in found if r["connection"] == "wired"]
    wireless = [r for r in found if r["connection"] == "wireless"]
    assert wired and wireless
    assert all(r["band"] is None and r["rssi"] is None and r["connected_seconds"] is None for r in wired)
    # A band comes only from a connection key; the one wireless client the router does not attach has none.
    assert all(r["band"] in ("2.4GHz", "5GHz", "6GHz") for r in wireless if r["mac"] != "AA:BB:CC:00:00:2E")
    one = next(r for r in wireless if r["rssi"] is not None and r["connected_seconds"])
    assert isinstance(one["rssi"], int) and one["rssi"] < 0
    assert isinstance(one["connected_seconds"], int) and one["connected_seconds"] > 0
    assert any(isinstance(r["rx_rate"], float) and isinstance(r["tx_rate"], float) for r in wireless)


async def test_names_follow_the_precedence(healthy):
    found = rows(await build_clients(healthy, CFG))
    assert {r["name_source"] for r in found} >= {"nickname", "dhcp", "vendor"}
    for r in found:
        record = {"nickName": r["nickname"], "name": r["dhcp_name"], "vendor": r["vendor"]}
        assert (r["name"], r["name_source"]) == name_and_source(record, r["mac"])
    assert all(r["name"] for r in found)


async def test_rows_are_sorted_by_node_then_name(healthy):
    found = rows(await build_clients(healthy, CFG, online=None))
    keys = [(r["node_mac"] is None, r["node_mac"] or "", r["name"].casefold()) for r in found]
    assert keys == sorted(keys)
    assert [r["node_mac"] for r in found if r["node_mac"] is None] == [None] * sum(
        1 for r in found if r["node_mac"] is None
    )  # clients with no node (the offline ones) come last
    assert found[-1]["node_mac"] is None


async def test_filter_by_node_label_or_mac(healthy):
    by_label = rows(await build_clients(healthy, CFG, node="node-1"))
    assert by_label and all(r["node_label"] == "node-1" and r["node_mac"] == NODE for r in by_label)
    assert rows(await build_clients(healthy, CFG, node="NODE-1")) == by_label
    assert rows(await build_clients(healthy, CFG, node=NODE.lower())) == by_label
    assert rows(await build_clients(healthy, CFG, node=NODE.replace(":", "-"))) == by_label
    everyone = rows(await build_clients(healthy, CFG))
    router_rows = rows(await build_clients(healthy, CFG, node=ROUTER))
    assert len(router_rows) + len(by_label) == len(everyone)


async def test_filter_by_unknown_node_is_empty(healthy):
    payload = await build_clients(healthy, CFG, node="no-such-node")
    assert payload["count"] == 0 and payload["clients"] == []


async def test_filter_6ghz(healthy):
    found = rows(await build_clients(healthy, CFG, connection="6GHz"))
    assert found and all(r["band"] == "6GHz" and r["connection"] == "wireless" for r in found)


@pytest.mark.parametrize("band", ["2.4GHz", "5GHz"])
async def test_filter_by_band(healthy, band):
    found = rows(await build_clients(healthy, CFG, connection=band))
    assert found and all(r["band"] == band for r in found)


async def test_filter_wired_and_wireless_partition_the_clients(healthy):
    everyone = await build_clients(healthy, CFG)
    wired = rows(await build_clients(healthy, CFG, connection="wired"))
    wireless = rows(await build_clients(healthy, CFG, connection="wireless"))
    assert wired and wireless and all(r["connection"] == "wired" for r in wired)
    assert len(wired) + len(wireless) == everyone["count"]


async def test_online_filter(healthy):
    online = rows(await build_clients(healthy, CFG))
    offline = rows(await build_clients(healthy, CFG, online=False))
    both = rows(await build_clients(healthy, CFG, online=None))
    assert online == rows(await build_clients(healthy, CFG, online=True))
    unknown = [r for r in both if r["online"] is None]
    assert offline and all(r["online"] is False for r in offline)
    assert len(both) == len(online) + len(offline) + len(unknown)
    # An offline client has no node and no band: the router attaches only connected clients (plan Task 6).
    assert all(r["node_mac"] is None and r["node_label"] is None and r["band"] is None for r in offline)
    assert all(r["rssi"] is None and r["connected_seconds"] is None for r in offline)


async def test_query_matches_ip_and_name(healthy):
    first = next(r for r in rows(await build_clients(healthy, CFG)) if r["ip"])
    by_ip = rows(await build_clients(healthy, CFG, query=first["ip"]))
    assert first in by_ip and all(first["ip"] in (r["ip"] or "") for r in by_ip)
    by_name = rows(await build_clients(healthy, CFG, query=first["name"].upper()))
    assert first in by_name


async def test_query_matches_mac_vendor_and_nickname(healthy):
    everyone = rows(await build_clients(healthy, CFG, online=None))
    pick = next(r for r in everyone if r["nickname"] and r["vendor"])
    assert pick in rows(await build_clients(healthy, CFG, online=None, query=pick["mac"].lower()))
    assert pick in rows(await build_clients(healthy, CFG, online=None, query=pick["vendor"][:6]))
    assert pick in rows(await build_clients(healthy, CFG, online=None, query=pick["nickname"]))
    assert rows(await build_clients(healthy, CFG, online=None, query="zz-no-such-client")) == []


async def test_stale_node_clients_stay_attached_to_the_node(stale):
    found = rows(await build_clients(stale, CFG))
    assert any(r["node_mac"] == NODE and r["node_label"] == "node-1" for r in found)
    # The node is reported offline, but its clients are still online clients of it: nothing is dropped.
    assert all(r["node_mac"] for r in found)


async def test_a_client_seen_on_two_nodes_goes_to_the_node_its_record_names(healthy, stale):
    """The router lists a few clients under both the router (wired) and the node (2G_2). The client's own record
    (``isWL``, ``amesh_papMac``) says which is true."""
    found = {r["mac"]: r for r in rows(await build_clients(stale, CFG))}
    assert found["AA:BB:CC:00:00:39"]["node_mac"] == NODE and found["AA:BB:CC:00:00:39"]["connection"] == "wireless"
    assert found["AA:BB:CC:00:00:04"]["node_mac"] == ROUTER and found["AA:BB:CC:00:00:04"]["connection"] == "wired"
    assert len({r["mac"] for r in found.values()}) == len(found)  # each client once


async def test_attached_mac_missing_from_the_client_list_is_a_row_only_when_all_are_asked_for(healthy):
    """Two MACs are attached to a node but have no record in update_clients: the router does not say whether they are
    online, and Network Map does not show them (HARDWARE_VALIDATION.md step 9). Named by MAC, guest unknown."""
    macs = {"AA:BB:CC:00:00:03", "AA:BB:CC:00:00:2F"}
    found = {r["mac"]: r for r in rows(await build_clients(healthy, CFG, online=None)) if r["mac"] in macs}
    assert set(found) == macs
    for row in found.values():
        assert row["online"] is None and row["node_mac"] == ROUTER
        assert row["name"] == row["mac"] and row["name_source"] == "mac"
        assert row["guest"] is None and row["ip"] is None and row["vendor"] is None
    assert found["AA:BB:CC:00:00:2F"]["band"] == "5GHz"
    for online in (True, False):
        assert not macs & {r["mac"] for r in rows(await build_clients(healthy, CFG, online=online))}


async def test_the_aimesh_node_is_never_a_row(healthy, stale):
    for data in (healthy, stale):
        assert not {ROUTER, NODE} & {r["mac"] for r in rows(await build_clients(data, CFG, online=None))}


async def test_online_wired_client_the_router_does_not_attach_is_credited_to_the_router(healthy):
    """Spec section 4: a client behind a plain switch is credited to the router. It has no attachment of its own."""
    row = next(r for r in rows(await build_clients(healthy, CFG)) if r["mac"] == "AA:BB:CC:00:00:30")
    assert row["node_mac"] == ROUTER and row["connection"] == "wired" and row["band"] is None


async def test_online_wireless_client_without_attachment_uses_its_parent_and_leaves_band_unknown(healthy):
    row = next(r for r in rows(await build_clients(healthy, CFG)) if r["mac"] == "AA:BB:CC:00:00:2E")
    assert row["node_mac"] == ROUTER and row["connection"] == "wireless" and row["band"] is None


async def test_serves_stale_data_when_the_router_goes_away(sim_router):
    sim = await sim_router("healthy")
    first = await build_clients(sim.data, CFG)
    assert first["stale"] is False
    await sim.router.stop()
    sim.clock.advance(31)
    again = await build_clients(sim.data, CFG)
    assert again["stale"] is True and again["stale_reason"] == "unreachable" and again["age_seconds"] == 31.0
    assert again["clients"] == first["clients"]


# --- the tool ---------------------------------------------------------------------------------------------------


async def test_tool_contract_snapshot():
    assert_schema_snapshot("asusrouter_list_clients")


async def test_tool_is_read_only_and_filters_through_its_arguments(healthy):
    ctx = AppContext(CFG, healthy)
    async with Client(build_server(CFG, context=ctx)) as c:
        tool = next(t for t in (await c.list_tools()).tools if t.name == "asusrouter_list_clients")
        assert tool.title == "List clients"
        assert tool.annotations is not None and tool.annotations.read_only_hint is True
        assert set(tool.input_schema["properties"]) == {"node", "connection", "online", "query"}
        result = await c.call_tool("asusrouter_list_clients", {"connection": "6GHz"})
        both = await c.call_tool("asusrouter_list_clients", {"online": None})
        default = await c.call_tool("asusrouter_list_clients", {})
    assert not result.is_error and result.structured_content is not None
    assert result.structured_content["count"] >= 1
    assert all(r["band"] == "6GHz" for r in result.structured_content["clients"])
    assert default.structured_content is not None and both.structured_content is not None
    assert both.structured_content["count"] > default.structured_content["count"]  # online=null: offline too


async def test_tool_not_configured_names_the_variable(clean_env):
    from asusrouter_mcp.config import load_config

    async with Client(build_server(load_config({}))) as c:
        result = await c.call_tool("asusrouter_list_clients", {})
    assert result.is_error
    text = result.content[0].text  # type: ignore[union-attr]
    assert "not_configured:" in text and "ASUSROUTER_HOST" in text
