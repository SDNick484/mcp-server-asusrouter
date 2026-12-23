"""``asusrouter_get_topology`` (``reads/topology.py``): per AiMesh node, its state with the evidence, backhaul, ports,
and client counts, built from the ``healthy`` and ``stale_node`` fixture sets served by the fake router."""

from __future__ import annotations

import json
from typing import Any

import pytest
from mcp import Client

from asusrouter_mcp.cache import Freshness
from asusrouter_mcp.config import load_config
from asusrouter_mcp.context import AppContext
from asusrouter_mcp.reads.topology import build_topology
from asusrouter_mcp.server import build_server

from .contract import assert_schema_snapshot
from .simdata import CFG

pytestmark = pytest.mark.anyio

ROUTER = "AA:BB:CC:00:00:01"
NODE = "AA:BB:CC:00:00:02"


def by_mac(payload: Any) -> dict[str, Any]:
    return {row["mac"]: row for row in payload["nodes"]}


class FakeData:
    """``RouterData`` stand-in serving crafted parsed sources, for the cases the fixtures do not hold."""

    def __init__(self, sources: dict[str, Any], fresh: Freshness | None = None) -> None:
        self.sources = sources
        self.fresh = fresh or Freshness(False, 0.0, None)

    async def fetch(self, group: str) -> tuple[dict[str, Any], Freshness]:
        assert group in ("topology", "clients")
        return self.sources, self.fresh


def crafted(
    *,
    nodes: list[dict[str, Any]],
    attached: dict[str, dict[str, list[str]]] | None = None,
    ports: dict[str, dict[str, dict[str, Any]]] | None = None,
    identity: dict[str, Any] | None = None,
    records: dict[str, dict[str, Any]] | None = None,
) -> FakeData:
    return FakeData(
        {
            "onboarding": {"nodes": nodes, "attached": attached or {}, "wired": {}, "wireless": {}},
            "update_clients": records or {},
            "port_status": ports if ports is not None else {},
            "hook_identity": identity if identity is not None else {"lan_hwaddr": ROUTER},
        }
    )


def record(mac: str, **fields: Any) -> dict[str, Any]:
    return {"alias": mac, "mac": mac, "online": "1", "re_path": "0", "level": "0", **fields}


def port(is_on: str, label: str = "LAN1", rate: str = "1000") -> dict[str, Any]:
    return {"is_on": is_on, "ui_display": label, "link_rate": rate}


# --- the fixtures -----------------------------------------------------------------------------------------------


async def test_healthy_fixture_node_online_ethernet(healthy):
    node = by_mac(await build_topology(healthy, CFG))[NODE]
    assert node["state"] == "online"
    assert node["state_evidence"] == []
    assert node["router_reports_online"] is True
    assert node["backhaul"] == "ethernet"
    assert node["re_path"] == "16"
    # ASSUMPTION AR-015: the wired link rate is the letter code in wired_port; the parent is the router, whose
    # wired_mac lists this node.
    assert node["backhaul_rssi_dbm"] is None
    assert node["backhaul_link_rate_mbps"] == 1000
    assert node["backhaul_parent"] == ROUTER
    assert node["role"] == "node"
    assert node["label"] == "node-1"
    assert node["model"] == "ZenWiFi BD5"
    assert node["firmware"] == "3.0.0.6.102_58395-g61d1716_553-g86403_Q7PA"


async def test_router_comes_first_and_is_the_router_on_both_fixtures(healthy, stale):
    for data in (healthy, stale):
        nodes = (await build_topology(data, CFG))["nodes"]
        assert [n["mac"] for n in nodes] == [ROUTER, NODE]
        assert [n["role"] for n in nodes] == ["router", "node"]
        router = nodes[0]
        assert router["model"] == "ZenWiFi BT8"
        assert router["state"] == "online"
        assert router["backhaul"] is None  # the router has no backhaul: nothing to report
        assert router["backhaul_rssi_dbm"] is None
        assert router["backhaul_link_rate_mbps"] is None
        assert router["backhaul_parent"] is None


async def test_stale_fixture_marks_node_stale_with_evidence(stale):
    node = by_mac(await build_topology(stale, CFG))[NODE]
    assert node["state"] == "stale"
    assert node["router_reports_online"] is False
    assert "port_link_up" in node["state_evidence"]
    assert "clients_attached" in node["state_evidence"]
    assert "port_labels_blank" in node["state_evidence"]


async def test_stale_node_backhaul_is_unknown_with_the_raw_re_path(stale):
    """The router reports re_path 0 for the offline node and names no parent: the backhaul is not guessed."""
    node = by_mac(await build_topology(stale, CFG))[NODE]
    assert node["backhaul"] == "unknown"
    assert node["re_path"] == "0"
    assert node["backhaul_rssi_dbm"] is None
    assert node["backhaul_link_rate_mbps"] is None
    assert node["backhaul_parent"] is None


async def test_ports_have_labels_on_healthy(healthy):
    nodes = by_mac(await build_topology(healthy, CFG))
    assert nodes[NODE]["ports"] == [
        {"port": "W0", "label": "2.5G 2", "up": False, "link_rate_mbps": 0},
        {"port": "L1", "label": "2.5G 1", "up": True, "link_rate_mbps": 1000},
    ]
    router_ports = {p["port"]: p for p in nodes[ROUTER]["ports"]}
    assert router_ports["W0"] == {"port": "W0", "label": "2.5G WAN", "up": True, "link_rate_mbps": 2500}
    assert router_ports["L3"]["label"] == "2.5G LAN3"
    assert all(p["label"] for p in nodes[NODE]["ports"])


async def test_blank_port_labels_are_null_not_invented(stale):
    node = by_mac(await build_topology(stale, CFG))[NODE]
    assert [p["label"] for p in node["ports"]] == [None, None]
    assert [p["up"] for p in node["ports"]] == [False, True]
    router = by_mac(await build_topology(stale, CFG))[ROUTER]
    assert next(p for p in router["ports"] if p["port"] == "U1")["label"] is None  # a blank label on a live router


async def test_client_counts_per_node(healthy, stale):
    healthy_nodes = by_mac(await build_topology(healthy, CFG))
    assert healthy_nodes[NODE]["client_counts"] == {
        "wired": 0,
        "wireless": {"2.4GHz": 1, "5GHz": 0, "6GHz": 0},
        "total": 1,
    }
    assert healthy_nodes[ROUTER]["client_counts"] == {
        "wired": 21,
        "wireless": {"2.4GHz": 23, "5GHz": 5, "6GHz": 1},
        "total": 51,  # one wireless client's band is not reported
    }
    stale_nodes = by_mac(await build_topology(stale, CFG))
    assert stale_nodes[NODE]["client_counts"] == {
        "wired": 0,
        "wireless": {"2.4GHz": 3, "5GHz": 2, "6GHz": 0},
        "total": 5,  # the router lists 7: one's record says offline, and one's puts it on the router's wire
    }


async def test_envelope_fields_and_freshness(healthy):
    payload = await build_topology(healthy, CFG)
    assert payload["system"] == "default"
    assert payload["generated_at"].endswith("Z")
    assert payload["stale"] is False
    assert "age_seconds" not in payload


async def test_payload_is_json_serialisable_and_carries_no_secret_shaped_key(stale):
    text = json.dumps(await build_topology(stale, CFG))
    assert "passw" not in text.lower() and "psk" not in text.lower()


# --- crafted cases ----------------------------------------------------------------------------------------------


async def test_powered_off_node_is_offline_not_stale():
    """Reported offline, every link down, no clients under it: no sign of life, so ``offline``."""
    data = crafted(
        nodes=[record(ROUTER), record(NODE, online="0", re_path="")],
        ports={NODE: {"W0": port("0", "2.5G 2", "0"), "L1": port("0", "2.5G 1", "0")}},
    )
    node = by_mac(await build_topology(data, CFG))[NODE]  # type: ignore[arg-type]
    assert node["state"] == "offline"
    assert node["state_evidence"] == []
    assert node["re_path"] is None  # an empty raw value is "not reported"


async def test_node_without_port_data_has_no_ports_and_can_still_be_stale_by_clients():
    data = crafted(
        nodes=[record(ROUTER), record(NODE, online="0")],
        attached={NODE: {"5G_1": ["AA:BB:CC:00:00:10"]}},
        ports={},
    )
    node = by_mac(await build_topology(data, CFG))[NODE]  # type: ignore[arg-type]
    assert node["ports"] == []
    assert node["state"] == "stale"
    assert node["state_evidence"] == ["clients_attached"]


@pytest.mark.parametrize(
    ("fields", "expected"),
    [
        ({"re_path": "16"}, "ethernet"),
        ({"re_path": "3", "pap5g": "AA:BB:CC:00:00:01"}, "5GHz"),
        ({"re_path": "2", "pap2g": "AA:BB:CC:00:00:01"}, "2.4GHz"),
        ({"re_path": "4"}, "5GHz"),
        ({"re_path": "128", "pap6g": "AA:BB:CC:00:00:01"}, "6GHz"),
        ({"re_path": "512"}, "mlo"),
        ({"re_path": "32"}, "ethernet"),
        ({"re_path": "4", "pap6g": "AA:BB:CC:00:00:01"}, "unknown"),
        ({"re_path": "5", "pap5g": "AA:BB:CC:00:00:01", "pap6g": "AA:BB:CC:00:00:01"}, "unknown"),
        ({"re_path": "7"}, "unknown"),
    ],
)
async def test_backhaul_is_decoded_by_derive_from_the_parent_fields(fields, expected):
    data = crafted(nodes=[record(ROUTER), record(NODE, **fields)])
    node = by_mac(await build_topology(data, CFG))[NODE]  # type: ignore[arg-type]
    assert node["backhaul"] == expected
    assert node["re_path"] == fields["re_path"]


async def test_wireless_backhaul_reports_the_signal_and_the_parent():
    """A node on 5 GHz: the band from re_path, the signal from rssi5g, the parent from the router's own ap5g."""
    # ASSUMPTION AR-015: rssi{band} is the uplink signal in dBm; pap{band} names the parent's ap{band}.
    data = crafted(
        nodes=[
            record(ROUTER, ap2g=ROUTER, ap5g="AA:BB:CC:00:00:31"),
            record(NODE, re_path="4", pap5g="AA:BB:CC:00:00:31", rssi5g="-57", rssi2g="-40"),
        ]
    )
    node = by_mac(await build_topology(data, CFG))[NODE]  # type: ignore[arg-type]
    assert node["backhaul"] == "5GHz"
    assert node["backhaul_rssi_dbm"] == -57
    assert node["backhaul_link_rate_mbps"] is None
    assert node["backhaul_parent"] == ROUTER


async def test_wireless_backhaul_with_no_signal_reported_has_a_null_signal():
    data = crafted(
        nodes=[record(ROUTER, ap6g="AA:BB:CC:00:00:32"), record(NODE, re_path="128", pap6g="AA:BB:CC:00:00:32")]
    )
    node = by_mac(await build_topology(data, CFG))[NODE]  # type: ignore[arg-type]
    assert (node["backhaul"], node["backhaul_rssi_dbm"], node["backhaul_parent"]) == ("6GHz", None, ROUTER)


async def test_contradictory_backhaul_reports_no_details():
    """re_path says 5 GHz and the one parent field says 6 GHz: unknown, and no signal or parent is picked."""
    data = crafted(
        nodes=[
            record(ROUTER, ap5g="AA:BB:CC:00:00:31", ap6g="AA:BB:CC:00:00:32"),
            record(NODE, re_path="4", pap6g="AA:BB:CC:00:00:32", rssi5g="-50", rssi6g="-60"),
        ]
    )
    node = by_mac(await build_topology(data, CFG))[NODE]  # type: ignore[arg-type]
    assert node["backhaul"] == "unknown"
    assert (node["backhaul_rssi_dbm"], node["backhaul_link_rate_mbps"], node["backhaul_parent"]) == (None, None, None)


async def test_wired_node_behind_another_node_names_that_node_as_parent():
    third = "AA:BB:CC:00:00:03"
    data = crafted(
        nodes=[
            record(ROUTER, wired_mac=[NODE]),
            record(NODE, re_path="32", wired_mac=[third], wired_port={"wan_port": {"WAN 0": {"link_rate": "Q"}}}),
            record(third, re_path="64", wired_port={"wan_port": {"WAN 0": {"link_rate": "M"}}}),
        ]
    )
    rows = by_mac(await build_topology(data, CFG))  # type: ignore[arg-type]
    assert (rows[NODE]["backhaul_parent"], rows[NODE]["backhaul_link_rate_mbps"]) == (ROUTER, 2500)
    assert (rows[third]["backhaul_parent"], rows[third]["backhaul_link_rate_mbps"]) == (NODE, 100)


async def test_the_router_row_has_no_backhaul_details_even_if_its_record_has_them():
    data = crafted(nodes=[record(ROUTER, re_path="16", rssi5g="-40"), record(NODE)])
    router = by_mac(await build_topology(data, CFG))[ROUTER]  # type: ignore[arg-type]
    assert (router["backhaul_rssi_dbm"], router["backhaul_link_rate_mbps"], router["backhaul_parent"]) == (
        None,
        None,
        None,
    )


async def test_router_is_found_by_its_lan_mac_even_when_listed_second():
    data = crafted(nodes=[record(NODE, re_path="16"), record(ROUTER)])
    nodes = (await build_topology(data, CFG))["nodes"]  # type: ignore[arg-type]
    assert [(n["mac"], n["role"]) for n in nodes] == [(ROUTER, "router"), (NODE, "node")]


async def test_router_identified_by_label_mac_when_lan_hwaddr_is_absent():
    data = crafted(nodes=[record(NODE), record(ROUTER)], identity={"label_mac": ROUTER.lower()})
    nodes = (await build_topology(data, CFG))["nodes"]  # type: ignore[arg-type]
    assert [n["role"] for n in nodes] == ["router", "node"]


async def test_router_identity_not_reported_falls_back_to_the_first_listed():
    """The router's own MAC is absent (a key the router did not answer): the first listed is the router
    (ASSUMPTION AR-008)."""
    data = crafted(nodes=[record(ROUTER), record(NODE)], identity={})
    nodes = (await build_topology(data, CFG))["nodes"]  # type: ignore[arg-type]
    assert [(n["mac"], n["role"]) for n in nodes] == [(ROUTER, "router"), (NODE, "node")]


async def test_blank_alias_and_model_are_null_and_macs_are_uppercase():
    data = crafted(nodes=[record(ROUTER), {"mac": NODE.lower(), "online": "1", "alias": " "}])
    node = by_mac(await build_topology(data, CFG))[NODE]  # type: ignore[arg-type]
    assert node["label"] is None and node["model"] is None and node["firmware"] is None


async def test_unrecognised_ports_fields_are_not_guessed():
    data = crafted(
        nodes=[record(ROUTER)],
        ports={ROUTER: {"L1": {"is_on": "1", "ui_display": "LAN1", "link_rate": "fast"}}},
    )
    row = by_mac(await build_topology(data, CFG))[ROUTER]  # type: ignore[arg-type]
    assert row["ports"] == [{"port": "L1", "label": "LAN1", "up": True, "link_rate_mbps": None}]


async def test_stale_data_is_reported_in_the_envelope():
    data = crafted(nodes=[record(ROUTER)])
    data.fresh = Freshness(True, 125.04, "unreachable")
    payload = await build_topology(data, CFG)  # type: ignore[arg-type]
    assert payload["stale"] is True
    assert payload["age_seconds"] == 125.0
    assert payload["stale_reason"] == "unreachable"


# --- through the server -----------------------------------------------------------------------------------------


async def test_tool_is_listed_read_only_and_returns_the_payload(sim_router):
    sim = await sim_router("stale_node")
    async with Client(build_server(CFG, context=AppContext(CFG, sim.data))) as c:
        tools = {t.name: t for t in (await c.list_tools()).tools}
        tool = tools["asusrouter_get_topology"]
        assert tool.title == "Get AiMesh topology"
        assert tool.annotations is not None and tool.annotations.read_only_hint is True
        result = await c.call_tool("asusrouter_get_topology", {})
    assert not result.is_error
    payload = result.structured_content
    assert payload is not None
    assert {"system", "generated_at", "stale"} <= set(payload)
    assert [n["state"] for n in payload["nodes"]] == ["online", "stale"]


async def test_tool_not_configured_names_the_variables():
    async with Client(build_server(load_config({}))) as c:
        result = await c.call_tool("asusrouter_get_topology", {})
    assert result.is_error
    text = result.content[0].text  # type: ignore[union-attr]
    assert "not_configured:" in text
    assert "ASUSROUTER_HOST" in text


def test_output_schema_snapshot():
    assert_schema_snapshot("asusrouter_get_topology")


async def test_router_identity_naming_no_listed_node_also_falls_back_to_the_first_listed():
    data = crafted(nodes=[record(ROUTER), record(NODE)], identity={"lan_hwaddr": "AA:BB:CC:00:00:99"})
    nodes = (await build_topology(data, CFG))["nodes"]  # type: ignore[arg-type]
    assert [(n["mac"], n["role"]) for n in nodes] == [(ROUTER, "router"), (NODE, "node")]
