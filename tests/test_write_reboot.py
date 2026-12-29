"""``asusrouter_reboot`` (``write_tools/reboot.py``, spec section 11): one restart, of the router or of one AiMesh node,
previewed with what will drop, sent once, and never claimed to have happened.

How a real router answers, and how long it is gone, was never captured. The fake router here takes the request and stays
up: that is a stand-in, not a finding (ASSUMPTION AR-028, ASSUMPTION AR-029).
"""

from __future__ import annotations

import json
import re

import pytest
from asusrouter.modules.common.command import DEVICE_LIST_KEY, ARActionMode, ARService
from asusrouter.modules.endpoint import build_push_request
from asusrouter.modules.service.action import build_service_request
from mcp import Client

from asusrouter_mcp import server
from asusrouter_mcp.allowlist import build_hook
from asusrouter_mcp.config import load_config
from asusrouter_mcp.context import make_context
from asusrouter_mcp.data import SOURCES
from asusrouter_mcp.errors import NotAllowed
from asusrouter_mcp.remote import tier_of
from asusrouter_mcp.write_tools import reboot
from asusrouter_mcp.writes import WriteAction, WriteAllowlist

from .test_remote import automation_cfg, mcp_client, running, service_token, token

pytestmark = pytest.mark.anyio

TOOL = "asusrouter_reboot"
ROUTER = "AA:BB:CC:00:00:01"
NODE = "AA:BB:CC:00:00:02"
FAR = "AA:BB:CC:00:00:E1"  # a second node, only in the crafted topologies
FARTHER = "AA:BB:CC:00:00:E2"
WRITES = {"ASUSROUTER_ENABLE_WRITES": "true"}
DISRUPTIVE = {"ASUSROUTER_ENABLE_DISRUPTIVE": "true"}
ROUTER_SENT = {"action_mode": "apply", "rc_service": "reboot"}
NODE_SENT = {"action_mode": "device_reboot", "device_list": NODE}

ONBOARDING = "ajax_onboarding.asp"
CLIENTS = "update_clients.asp"
PORTS = "get_port_status.cgi?node_mac=all"
IDENTITY = f"appGet.cgi?{build_hook(SOURCES['hook_identity'].request)}"
_NODES = re.compile(r"get_cfg_clientlist = \[(\[.*?\])\]\[0\];", re.S)


@pytest.fixture
async def rig(write_rig):
    return await write_rig(disruptive=True)


def edit_nodes(rig, edit) -> None:
    """Change the AiMesh list the fake router answers with: ``edit`` gets the node records."""
    text = rig.router.responses[ONBOARDING]
    found = _NODES.search(text)
    assert found is not None
    nodes = json.loads(found.group(1))
    edit(nodes)
    rig.router.responses[ONBOARDING] = text[: found.start(1)] + json.dumps(nodes) + text[found.end(1) :]


def add_node(rig, mac: str, label: str, **fields) -> None:
    """A second node like the first, on a wireless backhaul to whichever node has the access point ``pap5g``."""

    def edit(nodes):
        nodes.append({**nodes[1], "mac": mac, "alias": label, "re_path": "4", "ap5g": "", "wired_mac": [], **fields})

    edit_nodes(rig, edit)


# --- off by default ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("env", [{}, WRITES, DISRUPTIVE], ids=["no flag", "writes only", "disruptive only"])
async def test_the_tool_and_its_templates_do_not_exist_without_both_flags(env):
    async with Client(server.build_server(load_config(env))) as c:
        listed = {t.name for t in (await c.list_tools()).tools}
        assert set(server.TOOL_ORDER) <= listed and TOOL not in listed
        assert (await c.call_tool(TOOL, {"target": "router"})).is_error
    writes = make_context(load_config({**env, "ASUSROUTER_HOST": "router.example.com"})).writes
    assert writes is None or not [name for name in writes._allowlist.actions if name.startswith("reboot")]


async def test_with_both_flags_it_is_a_destructive_power_off_tool():
    mcp = server.build_server(load_config({**WRITES, **DISRUPTIVE}))
    async with Client(mcp) as c:
        (tool,) = [t for t in (await c.list_tools()).tools if t.name == TOOL]
    assert tool.annotations.destructive_hint is True and tool.annotations.idempotent_hint is False
    assert tool.annotations.read_only_hint is False
    assert tier_of(mcp._tool_manager.get_tool(TOOL).fn).tier == "power-off"
    assert tool.input_schema["required"] == ["target"]
    assert tool.input_schema["properties"]["target"]["type"] == "string"  # one target, never a list


# --- the two templates, and the request that cannot be built ----------------------------------------------------------


def test_the_requests_are_the_librarys():
    allowlist = WriteAllowlist(reboot.ACTIONS, disruptive=True)
    assert allowlist.build(reboot.NODE, {"device_list": NODE}) == build_push_request(
        ARActionMode.AIMESH_REBOOT, {DEVICE_LIST_KEY: NODE}
    )
    assert json.loads(allowlist.build(reboot.ROUTER, {})) == json.loads(build_service_request(ARService.REBOOT))


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"device_list": ""},
        {"device_list": " "},
        {"device_list": "all"},
        {"device_list": NODE.lower()},
        {"device_list": NODE[:-1]},
        {"device_list": f"{NODE},"},
        {"device_list": f"{NODE}\n"},
        {"device_list": f"{NODE},{ROUTER}"},
        {"device_list": f"{NODE}>{FAR}"},
        {"device_list": [NODE]},
        {"device_list": None},
        {"node_list": NODE},
        {"device_list": NODE, "extra": "1"},
    ],
    ids=str,
)
def test_a_node_restart_without_exactly_one_node_cannot_be_built(params):
    # The library says this mode without a device list restarts the router and every node.
    allowlist = WriteAllowlist(reboot.ACTIONS, disruptive=True)
    with pytest.raises(NotAllowed, match="Nothing was sent"):
        allowlist.build(reboot.NODE, params)


def test_no_template_has_the_mesh_wide_mode_without_its_device_list():
    for action in reboot.ACTIONS:
        assert action.disruptive and action.read_back == ()
        if action.mode != "apply":
            assert (action.mode, dict(action.fixed), set(action.params)) == ("device_reboot", {}, {"device_list"})
    # And the framework does not let anyone declare one.
    with pytest.raises(ValueError, match="no stated target"):
        WriteAction(name="mesh", service=None, mode="device_reboot", disruptive=True)
    # Nor may the router's own template carry a list.
    with pytest.raises(NotAllowed):
        WriteAllowlist(reboot.ACTIONS, disruptive=True).build(reboot.ROUTER, {"device_list": NODE})


# --- the router ----------------------------------------------------------------------------------------------------


async def test_the_router_preview_says_everything_drops_and_sends_nothing(rig):
    preview = await rig.call(TOOL, target="router")
    assert preview["status"] == "preview" and preview["confirm_token"]
    assert preview["current"] == {"target": f"the router ({ROUTER})", "nodes": [f"node-1 ({NODE})"]}
    assert preview["changes"] == [{"setting": "router", "before": "running", "after": "restarting"}]
    assert preview["request"] == {"service": "reboot"}
    for phrase in ("Every client", "internet connection", "not known", "node-1"):
        assert phrase in preview["effect"], phrase
    assert rig.router.writes == []


@pytest.mark.parametrize("spelling", ["router", " Router ", "ROUTER"])
async def test_the_router_is_restarted_once_and_not_claimed(rig, spelling):
    token = (await rig.call(TOOL, target="router"))["confirm_token"]
    done = await rig.call(TOOL, target=spelling, confirm_token=token)
    assert done["status"] == "unconfirmed"
    assert "in a few minutes" in done["message"] and "do not repeat it blindly" in done["message"]
    assert rig.router.writes == [ROUTER_SENT]
    assert rig.clock.slept == []  # it does not poll a router that is going down


# --- a node --------------------------------------------------------------------------------------------------------


async def test_the_node_preview_names_the_clients_that_drop(rig):
    preview = await rig.call(TOOL, target=NODE)
    assert preview["status"] == "preview"
    assert preview["current"] == {
        "target": f"node-1 ({NODE})",
        "state": "online",
        "clients": ["client-12 (AA:BB:CC:00:00:0F)"],
        "downstream_nodes": [],
        "downstream_clients": [],
        "nodes_with_unknown_uplink": [],
    }
    assert preview["changes"] == [{"setting": "node", "before": "online", "after": "restarting"}]
    assert preview["request"] == {"device_list": NODE}
    effect = preview["effect"]
    for phrase in ("1 client", "How long", "not known", "wired device", "No other node"):
        assert phrase in effect, phrase
    assert rig.router.writes == []


@pytest.mark.parametrize("spelling", [NODE, NODE.lower(), f" {NODE} ", NODE.replace(":", "-")])
async def test_one_node_is_restarted_once_and_not_claimed(rig, spelling):
    token = (await rig.call(TOOL, target=NODE))["confirm_token"]
    done = await rig.call(TOOL, target=spelling, confirm_token=token)
    assert done["status"] == "unconfirmed" and rig.router.writes == [NODE_SENT]


async def test_a_token_for_one_target_does_not_restart_another(rig):
    token = (await rig.call(TOOL, target=NODE))["confirm_token"]
    assert (await rig.error(TOOL, target="router", confirm_token=token)).startswith("confirm_token_mismatch: ")
    assert rig.router.writes == []


async def test_a_client_that_moved_since_the_preview_asks_again(rig):
    token = (await rig.call(TOOL, target=NODE))["confirm_token"]
    text = rig.router.responses[CLIENTS]
    rig.router.responses[CLIENTS] = text.replace("client-12", "client-99")
    again = await rig.call(TOOL, target=NODE, confirm_token=token)
    assert again["status"] == "state_changed" and again["current"]["clients"] == ["client-99 (AA:BB:CC:00:00:0F)"]
    assert rig.router.writes == []


async def test_the_nodes_downstream_and_their_clients_are_named(rig):
    # ASSUMPTION AR-015: a node's parent is the one whose access point it names.
    add_node(rig, FAR, "node-2", pap5g="AA:BB:CC:00:00:46", ap5g="AA:BB:CC:00:00:E3")  # node-1's 5 GHz radio
    add_node(rig, FARTHER, "node-3", pap5g="AA:BB:CC:00:00:E3")  # behind node-2, so behind node-1 too
    text = rig.router.responses[ONBOARDING]
    listed = '{"AA:BB:CC:00:00:01":{"2G_1":{'
    assert listed in text
    extra = f'"{FARTHER}":{{"5G_1":{{"AA:BB:CC:00:00:14":{{"ip":"192.0.2.9","rssi":"-50"}}}}}},'
    rig.router.responses[ONBOARDING] = text.replace(listed, "{" + extra + listed[1:])
    text = rig.router.responses[ONBOARDING].replace('"6G_1":{"AA:BB:CC:00:00:14"', '"6G_1":{"AA:BB:CC:00:00:E9"')
    rig.router.responses[ONBOARDING] = text

    preview = await rig.call(TOOL, target=NODE)
    current = preview["current"]
    assert current["downstream_nodes"] == [f"node-2 ({FAR})", f"node-3 ({FARTHER})"]
    assert current["downstream_clients"] == ["client-18 (AA:BB:CC:00:00:14)"]
    assert current["clients"] == ["client-12 (AA:BB:CC:00:00:0F)"] and current["nodes_with_unknown_uplink"] == []
    assert "node-2" in preview["effect"] and "node-3" in preview["effect"]


async def test_a_node_beside_it_is_not_said_to_drop(rig):
    add_node(rig, FAR, "node-2", pap5g="AA:BB:CC:00:00:31")  # the router's 5 GHz radio
    preview = await rig.call(TOOL, target=NODE)
    assert preview["current"]["downstream_nodes"] == preview["current"]["nodes_with_unknown_uplink"] == []
    assert "node-2" not in preview["effect"]


@pytest.mark.parametrize("fields", [{"re_path": "0"}, {"re_path": "512"}, {"pap5g": "AA:BB:CC:00:00:EE"}], ids=str)
async def test_a_node_whose_uplink_is_not_reported_is_said_to_be_unknown(rig, fields):
    add_node(rig, FAR, "node-2", **fields)
    add_node(rig, FARTHER, "node-3", pap5g="AA:BB:CC:00:00:E3", ap5g="AA:BB:CC:00:00:E3")  # names itself: no parent
    preview = await rig.call(TOOL, target=NODE)
    assert preview["current"]["nodes_with_unknown_uplink"] == [f"node-2 ({FAR})", f"node-3 ({FARTHER})"]
    assert preview["current"]["downstream_nodes"] == []
    assert "node-2" in preview["effect"] and "not known whether" in preview["effect"]


async def test_a_loop_of_parents_ends_as_unknown(rig):
    add_node(rig, FAR, "node-2", ap5g="AA:BB:CC:00:00:E3", pap5g="AA:BB:CC:00:00:E4")
    add_node(rig, FARTHER, "node-3", ap5g="AA:BB:CC:00:00:E4", pap5g="AA:BB:CC:00:00:E3")
    preview = await rig.call(TOOL, target=NODE)
    assert len(preview["current"]["nodes_with_unknown_uplink"]) == 2


# --- the stale node: open until hardware answers it ---------------------------------------------------------------


async def test_a_stale_node_can_be_asked_but_nothing_is_promised(write_rig):
    # ASSUMPTION AR-030: whether the request reaches a node in this state is not known.
    rig = await write_rig(disruptive=True, profile="stale_node")
    preview = await rig.call(TOOL, target=NODE)
    assert preview["current"]["state"] == "stale" and len(preview["current"]["clients"]) == 5
    assert "may do nothing" in preview["effect"] and "not known" in preview["effect"]
    assert "node-1 restarts" not in preview["effect"]
    done = await rig.call(TOOL, target=NODE, confirm_token=preview["confirm_token"])
    assert done["status"] == "unconfirmed" and rig.router.writes == [NODE_SENT]


async def test_a_node_with_no_sign_of_life_is_called_offline(write_rig):
    rig = await write_rig(disruptive=True, profile="stale_node")
    rig.router.responses[PORTS] = json.dumps({"node_info": {}, "port_info": {}})
    rig.router.responses[ONBOARDING] = re.sub(
        r"get_allclientlist = .*", "get_allclientlist = [{}][0];", rig.router.responses[ONBOARDING]
    )
    preview = await rig.call(TOOL, target=NODE)
    assert preview["current"]["state"] == "offline" and "may do nothing" in preview["effect"]


async def test_a_node_that_turned_stale_since_the_preview_asks_again(rig):
    token = (await rig.call(TOOL, target=NODE))["confirm_token"]
    edit_nodes(rig, lambda nodes: nodes[1].update(online="0"))
    assert (await rig.call(TOOL, target=NODE, confirm_token=token))["status"] == "state_changed"
    assert rig.router.writes == []


# --- refusals ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "target", ["", "all", "mesh", "nodes", "node-1", "*", f"{NODE},{ROUTER}", f"{NODE} {FAR}", f"{NODE};reboot", "é"]
)
async def test_anything_but_the_router_or_one_mac_is_refused_before_the_router_is_asked(rig, target):
    error = await rig.error(TOOL, target=target)
    assert error.startswith("write_refused: ") and "Nothing was changed" in error
    assert rig.router.requests == []


async def test_a_mac_that_is_no_node_is_refused(rig):
    for mac in (FAR, "AA:BB:CC:00:00:0F", "FF:FF:FF:FF:FF:FF", "00:00:00:00:00:00"):  # the second is a client
        error = await rig.error(TOOL, target=mac)
        assert error.startswith("write_refused: ") and "asusrouter_get_topology" in error
    assert rig.router.writes == []


async def test_the_routers_own_mac_is_refused_as_a_node(rig):
    error = await rig.error(TOOL, target=ROUTER)
    assert error.startswith("write_refused: ") and 'target "router"' in error
    # Also when the list does not put the router first: its identity decides, never its place.
    edit_nodes(rig, lambda nodes: nodes.reverse())
    assert (await rig.error(TOOL, target=ROUTER)).startswith("write_refused: ")
    assert (await rig.call(TOOL, target=NODE))["request"] == {"device_list": NODE}
    assert rig.router.writes == []


@pytest.mark.parametrize("target", ["router", ROUTER, NODE])
async def test_a_list_that_does_not_name_the_router_is_refused(rig, target):
    # The read tools then take the first in the list for the router. A restart does not rest on that.
    identity = json.loads(rig.router.responses[IDENTITY])
    rig.router.responses[IDENTITY] = json.dumps({**identity, "lan_hwaddr": "", "label_mac": FAR})
    assert (await rig.error(TOOL, target=target)).startswith("write_refused: ")
    assert rig.router.writes == []


@pytest.mark.parametrize("capability", [None, {}, {"2": 0}, {"2": 2}, {"2": "x"}, {"16": 1}], ids=str)
async def test_a_node_the_router_does_not_say_it_can_restart_is_refused(rig, capability):
    # ASSUMPTION AR-029: capability 2, bit 0, as the library checks it before it sends a node restart.
    edit_nodes(rig, lambda nodes: nodes[1].update(capability=capability))
    error = await rig.error(TOOL, target=NODE)
    assert error.startswith("write_refused: ") and rig.router.writes == []


@pytest.mark.parametrize("target", ["router", NODE])
@pytest.mark.parametrize("broken", [ONBOARDING, IDENTITY])
async def test_nothing_is_previewed_when_the_topology_cannot_be_read(rig, target, broken):
    rig.router.responses[broken] = "busy"
    assert (await rig.error(TOOL, target=target)).startswith("parse_failed: ")
    assert rig.router.writes == []


@pytest.mark.parametrize("broken", [CLIENTS, PORTS])
async def test_a_node_is_not_previewed_when_what_drops_cannot_be_read(rig, broken):
    rig.router.responses[broken] = "busy"
    assert (await rig.error(TOOL, target=NODE)).startswith("parse_failed: ")


@pytest.mark.parametrize("target", ["router", NODE])
async def test_a_topology_that_can_no_longer_be_read_stops_the_confirmation(rig, target):
    token = (await rig.call(TOOL, target=target))["confirm_token"]
    rig.router.responses[ONBOARDING] = "busy"
    assert (await rig.error(TOOL, target=target, confirm_token=token)).startswith("parse_failed: ")
    assert rig.router.writes == []


# --- never claimed, never repeated ----------------------------------------------------------------------------------


@pytest.mark.parametrize("target", ["router", NODE])
@pytest.mark.parametrize(
    "answer",
    [
        None,
        {"modify": "1", "run_service": "reboot", "restart_needed_time": "90"},
        {"modify": "0"},
        {"modify": "0", "run_service": "other"},
        {"error_status": "2"},
        "OK",
        "",
    ],
    ids=str,
)
async def test_no_answer_makes_it_applied_and_it_is_sent_once(rig, target, answer):
    rig.router.answer = answer
    done = await rig.confirm(TOOL, target=target)
    assert done["status"] == "unconfirmed" and len(rig.router.writes) == 1


@pytest.mark.parametrize("target", ["router", NODE])
async def test_a_router_that_goes_away_without_answering_is_not_asked_again(rig, target):
    rig.router.drops = True
    done = await rig.confirm(TOOL, target=target)
    assert done["status"] == "unconfirmed" and len(rig.router.writes) == 1


async def test_a_read_never_restarts_anything(write_rig):
    # Manual only: a stale node, seen by every read tool, leads to no write.
    rig = await write_rig(disruptive=True, profile="stale_node")
    for name in server.TOOL_ORDER:
        await rig.call(name)
    assert rig.router.writes == []


# --- who may call it ------------------------------------------------------------------------------------------------


async def as_caller(rig, cfg, jwt_token, **args):
    """The tool called over HTTP behind Access, as the caller the JWT names."""
    mcp = server.build_server(rig.ctx.config, context=rig.ctx)
    headers = {"cf-access-jwt-assertion": jwt_token}
    async with running(cfg, [], server=mcp) as base, mcp_client(f"{base}/thing/mcp", headers) as c:
        preview = await c.call_tool(TOOL, args)
        if preview.is_error:
            return preview.content[0].text
        done = await c.call_tool(TOOL, {**args, "confirm_token": preview.structured_content["confirm_token"]})
        return done.structured_content["status"]


async def test_with_the_default_tiers_an_admitted_service_token_restarts_the_router_alone(rig):
    # Not wished for: it is what the shared default does, and what the README and the PR warn of. If this fails, the
    # shared default changed, and the warnings are out of date.
    assert await as_caller(rig, automation_cfg(), service_token(), target="router") == "unconfirmed"
    assert rig.router.writes == [ROUTER_SENT]


async def test_automation_tiers_read_keeps_a_service_token_from_even_a_preview(rig):
    answer = await as_caller(rig, automation_cfg(frozenset({"read"})), service_token(), target="router")
    assert "This tool needs a person; automated callers may only use: read." in answer
    assert rig.router.requests == []


async def test_a_persons_login_is_not_asked_again_by_the_server(rig):
    # The tier asks nobody (only "costly" does), so the preview the assistant shows is the one chance to say no.
    cfg = automation_cfg(frozenset({"read"}))
    assert await as_caller(rig, cfg, token(), target="router") == "unconfirmed"
