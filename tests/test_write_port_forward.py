"""``asusrouter_set_port_forward`` (plan row H5) against the fake router that can be written to. What the router does
with a rule list is a model of it (ASSUMPTION AR-026): no real router, no LAN."""

from __future__ import annotations

from typing import Any

import pytest
from mcp.server.request_state import RequestStateBoundary
from mcp.shared.exceptions import MCPError
from mcp_types import ElicitResult, InputRequiredResult

from asusrouter_mcp import remote
from asusrouter_mcp.server import build_server
from asusrouter_mcp.write_tools import port_forward

from .test_remote import automation_cfg, http_client, running, say_yes, token

pytestmark = pytest.mark.anyio

TOOL = port_forward.TOOL
ROUTER = "192.0.2.1"
HOST = "192.0.2.21"  # in the healthy fixture's client list, named client-75
QUIET = "192.0.2.200"  # in the subnet, in no client record

WEB = f"<web>8443>{QUIET}>443>TCP>"
SOURCED = "<game>7000:7010>192.0.2.30>>UDP>203.0.113.0/24"
SHORT = "<old>2222>192.0.2.31>22>TCP"  # a row without the last, empty, column
TRAILING = "<legacy>2323>192.0.2.32>23>TCP>>"  # a row with the extra column asusrouter 1.21.4 writes
OTHERS = WEB + SOURCED + SHORT + TRAILING

NEW_ROW = f"<camera>8080>{HOST}>80>TCP>"
ADD: dict[str, Any] = {
    "action": "add",
    "external_port": "8080",
    "protocol": "TCP",
    "lan_ip": HOST,
    "internal_port": 80,
    "name": "camera",
}
REMOVE: dict[str, Any] = {"action": "remove", "external_port": "8080", "protocol": "TCP"}


def state(rules: str = OTHERS, *, on: str = "1", ip: str = ROUTER, mask: str = "255.255.255.0") -> dict[str, str]:
    return {"vts_enable_x": on, "vts_rulelist": rules, "lan_ipaddr": ip, "lan_netmask": mask}


def answering(confirm: bool, asked: list[str] | None = None) -> Any:
    async def callback(context: Any, params: Any) -> ElicitResult:
        if asked is not None:
            asked.append(params.message)
        return ElicitResult(action="accept", content={"confirm": confirm})

    return callback


@pytest.fixture
def rig_for(write_rig):
    async def start(nvram: dict[str, str] | None = None, *, confirm: bool = True, asked: list[str] | None = None):
        options = {"elicitation_callback": answering(confirm, asked)}
        return await write_rig(nvram=state() if nvram is None else nvram, client_options=options)

    return start


async def refused(rig: Any, **args: object) -> str:
    text = await rig.error(TOOL, **args)
    assert text.startswith("write_refused: ") and "Nothing was changed" in text, text
    assert rig.router.writes == []
    return text


# --- adding ----------------------------------------------------------------------------------------------------------


async def test_the_preview_names_the_exposed_host_and_port(rig_for):
    rig = await rig_for()
    preview = await rig.call(TOOL, **ADD)
    assert preview["status"] == "preview" and rig.router.writes == []
    assert preview["changes"] == [
        {"setting": "port forwarding rule TCP 8080", "before": None, "after": f"camera: TCP 8080 -> {HOST}:80"}
    ]
    effect = preview["effect"]
    assert "internet" in effect and f"{HOST} (client-75)" in effect
    assert "port 80" in effect and "TCP port 8080" in effect
    assert preview["current"]["port_forwarding"] == "on"
    assert f"web: TCP 8443 -> {QUIET}:443" in preview["current"]["rules"]
    assert preview["request"] == {"service": "restart_firewall", "vts_rulelist": OTHERS + NEW_ROW}


async def test_an_added_rule_is_appended_and_every_other_rule_is_kept_byte_for_byte(rig_for):
    rig = await rig_for()
    done = await rig.confirm(TOOL, **ADD)
    assert done["status"] == "applied"
    assert rig.router.writes == [
        {"action_mode": "apply", "rc_service": "restart_firewall", "vts_rulelist": OTHERS + NEW_ROW}
    ]
    assert rig.router.nvram["vts_enable_x"] == "1"  # never sent


async def test_a_host_the_client_list_does_not_have_is_said_to_be_unnamed(rig_for):
    rig = await rig_for(state(""))
    preview = await rig.call(TOOL, **{**ADD, "lan_ip": QUIET})
    assert f"{QUIET} (no name in the client list)" in preview["effect"]
    assert preview["request"]["vts_rulelist"] == f"<camera>8080>{QUIET}>80>TCP>"


async def test_encoded_separators_are_decoded_and_the_rules_kept(rig_for):
    rig = await rig_for(state(OTHERS.replace("<", "&#60").replace(">", "&#62")))
    done = await rig.confirm(TOOL, **ADD)
    assert done["status"] == "applied" and rig.router.writes[0]["vts_rulelist"] == OTHERS + NEW_ROW


async def test_the_internal_port_is_the_external_one_unless_given_and_empty_for_a_range(rig_for):
    rig = await rig_for(state(""))
    single = await rig.call(TOOL, **{k: v for k, v in ADD.items() if k != "internal_port"})
    assert single["request"]["vts_rulelist"] == f"<camera>8080>{HOST}>8080>TCP>"
    both = {"action": "add", "external_port": "9000:9010", "protocol": "BOTH", "lan_ip": HOST, "name": "range"}
    ranged = await rig.call(TOOL, **both)
    assert ranged["request"]["vts_rulelist"] == f"<range>9000:9010>{HOST}>>BOTH>"
    assert "same port numbers" in ranged["effect"]


async def test_adding_the_rule_that_is_already_there_is_no_change(rig_for):
    rig = await rig_for(state(OTHERS + NEW_ROW))
    answer = await rig.call(TOOL, **ADD)
    assert answer["status"] == "no_change" and rig.router.writes == []


@pytest.mark.parametrize(
    "args",
    [
        {"external_port": "8443"},
        {"external_port": "8000:9000"},  # covers 8443
        {"external_port": "7005", "protocol": "UDP"},  # inside a rule's range, whatever its source
        {"external_port": "7005", "protocol": "BOTH"},
        {"external_port": "8443", "protocol": "BOTH"},
        {"external_port": "2222", "lan_ip": "192.0.2.31", "internal_port": 22, "name": "renamed"},
    ],
)
async def test_an_overlapping_rule_is_refused(rig_for, args):
    rig = await rig_for()
    new = {**ADD, **args}
    if ":" in new["external_port"]:
        del new["internal_port"]
    assert "already forwards" in await refused(rig, **new)


async def test_the_same_port_on_another_protocol_and_a_comma_list_beside_it(rig_for):
    rig = await rig_for(state("<a>80,443>192.0.2.30>>TCP>"))
    assert (await rig.call(TOOL, **{**ADD, "external_port": "443", "protocol": "UDP"}))["status"] == "preview"
    assert "already forwards" in await refused(rig, **{**ADD, "external_port": "443"})


async def test_adding_while_port_forwarding_is_off_is_refused(rig_for):
    for rules in ("", NEW_ROW):
        rig = await rig_for(state(rules, on="0"))
        assert "is off" in await refused(rig, **ADD)


@pytest.mark.parametrize(
    ("args", "why"),
    [
        ({"lan_ip": ROUTER}, "router's own address"),
        ({"lan_ip": "192.0.2.0"}, "network address"),
        ({"lan_ip": "192.0.2.255"}, "broadcast address"),
        ({"lan_ip": "198.51.100.7"}, "not inside"),
        ({"lan_ip": "203.0.113.9"}, "not inside"),
        ({"lan_ip": "192.0.2.021"}, "not an IPv4 address"),
        ({"lan_ip": "client-75"}, "not an IPv4 address"),
        ({"lan_ip": f"{HOST}/24"}, "not an IPv4 address"),
        ({"lan_ip": None}, "lan_ip"),
        ({"external_port": "0"}, "port"),
        ({"external_port": "65536"}, "port"),
        ({"external_port": "80,443"}, "port"),
        ({"external_port": "90:80"}, "port"),
        ({"external_port": "80:80"}, "port"),
        ({"external_port": "080"}, "port"),
        ({"external_port": "80\n"}, None),  # stripped: a plain 80
        ({"internal_port": 0}, "port"),
        ({"internal_port": 65536}, "port"),
        ({"external_port": "90:99"}, "internal_port"),
        ({"name": None}, "name"),
        ({"name": ""}, "name"),
        ({"name": " x"}, "name"),
        ({"name": "a>b"}, "name"),
        ({"name": "a<b"}, "name"),
        ({"name": "a'b"}, "name"),
        ({"name": "a;b"}, "name"),
        ({"name": "a&#62b"}, "name"),
        ({"name": "x" * 31}, "name"),
    ],
)
async def test_bad_arguments_are_refused(rig_for, args, why):
    rig = await rig_for()
    if why is None:
        assert (await rig.call(TOOL, **{**ADD, **args}))["status"] == "preview"
    else:
        assert why in await refused(rig, **{**ADD, **args})


@pytest.mark.parametrize(
    ("ip", "mask"),
    [
        ("", "255.255.255.0"),
        (ROUTER, ""),
        ("router", "255.255.255.0"),
        (ROUTER, "0.0.0.0"),
        (ROUTER, "0.0.0.255"),  # a host mask
        (ROUTER, "255.0.255.0"),
        (ROUTER, "255.255.255.255"),
    ],
)
async def test_nothing_is_added_when_the_subnet_cannot_be_read(rig_for, ip, mask):
    rig = await rig_for(state(ip=ip, mask=mask))
    assert "subnet" in await refused(rig, **ADD)


@pytest.mark.parametrize(
    "rules",
    [
        "junk",
        "junk" + WEB,
        WEB + "<",
        "<" + WEB,
        "<a>1>192.0.2.3>1",  # too few columns
        "<a>1>192.0.2.3>1>TCP>>x",  # a seventh column with something in it
        "<a>1>192.0.2.3>1>TCP>>>",
        "<a>1>192.0.2.3>1>SCTP>",
        "<a>x>192.0.2.3>1>TCP>",
        "<a>>192.0.2.3>1>TCP>",
        "<it's>1>192.0.2.3>1>TCP>",
        "<café>1>192.0.2.3>1>TCP>",
        "<a&#38b>1>192.0.2.3>1>TCP>",
        "<a;b>1>192.0.2.3>1>TCP>",
        "<a>1>192.0.2.3>1>TCP>&#60b&#621>192.0.2.3>1>UDP>",  # both spellings of a separator
    ],
)
async def test_a_list_that_cannot_be_kept_exactly_is_never_rewritten(rig_for, rules):
    rig = await rig_for(state(rules))
    for args in (ADD, REMOVE):
        assert "web UI" in await refused(rig, **args)


async def test_a_list_too_long_to_send_is_refused(rig_for):
    rules = "".join(f"<rule-{n:04d}>{n + 1000}>192.0.2.9>{n + 1000}>TCP>" for n in range(260))
    rig = await rig_for(state(rules))
    assert "too long" in await refused(rig, **ADD)


async def test_an_unknown_forwarding_state_is_refused(rig_for):
    rig = await rig_for(state(on=""))
    for args in (ADD, REMOVE):
        assert "on or off" in await refused(rig, **args)


# --- removing --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("on", ["1", "0"])
async def test_exactly_one_rule_is_removed_and_the_rest_kept_byte_for_byte(rig_for, on):
    rig = await rig_for(state(WEB + NEW_ROW + SOURCED + SHORT + TRAILING, on=on))
    preview = await rig.call(TOOL, **REMOVE)
    assert preview["changes"] == [
        {"setting": "port forwarding rule TCP 8080", "before": f"camera: TCP 8080 -> {HOST}:80", "after": None}
    ]
    assert f"{HOST} (client-75)" in preview["effect"]
    assert ("is off" in preview["effect"]) is (on == "0")
    done = await rig.call(TOOL, **REMOVE, confirm_token=preview["confirm_token"])
    assert done["status"] == "applied"
    assert rig.router.writes == [{"action_mode": "apply", "rc_service": "restart_firewall", "vts_rulelist": OTHERS}]
    assert rig.router.nvram["vts_enable_x"] == on


async def test_removing_the_last_rule_sends_an_empty_list(rig_for):
    rig = await rig_for(state(NEW_ROW))
    assert (await rig.confirm(TOOL, **REMOVE))["status"] == "applied"
    assert rig.router.nvram["vts_rulelist"] == ""


async def test_removing_a_rule_that_is_not_there_changes_nothing(rig_for):
    rig = await rig_for()
    answer = await rig.call(TOOL, **REMOVE)
    assert answer["status"] == "no_change" and rig.router.writes == []


@pytest.mark.parametrize(
    "args",
    [
        {"external_port": "7005", "protocol": "UDP"},  # inside a range
        {"external_port": "8443", "protocol": "BOTH"},  # the rule is TCP only
    ],
)
async def test_a_port_another_rule_covers_is_not_reported_as_closed(rig_for, args):
    rig = await rig_for()
    assert "covers part of it" in await refused(rig, **{**REMOVE, **args})


@pytest.mark.parametrize(
    "rules",
    [
        NEW_ROW + NEW_ROW,
        NEW_ROW + f"<b>8080>{QUIET}>80>TCP>203.0.113.0/24",
        NEW_ROW + f"<b>8000:8100>{QUIET}>>BOTH>",
    ],
)
async def test_a_port_with_more_than_one_rule_is_left_to_the_web_ui(rig_for, rules):
    rig = await rig_for(state(rules))
    assert "web UI" in await refused(rig, **REMOVE)


@pytest.mark.parametrize("extra", [{"lan_ip": HOST}, {"internal_port": 80}, {"name": "camera"}])
async def test_remove_takes_only_the_port_and_protocol(rig_for, extra):
    rig = await rig_for(state(NEW_ROW))
    assert "takes only" in await refused(rig, **REMOVE, **extra)


# --- the confirmations and the read-back -----------------------------------------------------------------------------


async def test_a_person_is_asked_on_the_preview_and_on_the_confirm(rig_for):
    asked: list[str] = []
    rig = await rig_for(asked=asked)
    await rig.confirm(TOOL, **ADD)
    assert len(asked) == 2 and all("internet" in message and HOST in message for message in asked)


async def test_a_no_stops_it(rig_for):
    rig = await rig_for(confirm=False)
    assert "Not confirmed" in await rig.error(TOOL, **ADD)
    assert rig.router.writes == []


async def test_a_client_that_cannot_ask_is_refused(write_rig):
    rig = await write_rig(nvram=state())
    assert "can't ask" in await rig.error(TOOL, **ADD)
    assert rig.router.writes == []


async def test_a_list_changed_since_the_preview_is_not_overwritten(rig_for):
    rig = await rig_for()
    preview = await rig.call(TOOL, **ADD)
    rig.router.nvram["vts_rulelist"] = WEB
    answer = await rig.call(TOOL, **ADD, confirm_token=preview["confirm_token"])
    assert answer["status"] == "state_changed" and rig.router.writes == []


async def test_a_write_the_router_does_not_save_is_not_reported_as_applied(rig_for):
    rig = await rig_for()
    rig.router.saves = False
    assert (await rig.confirm(TOOL, **ADD))["status"] == "not_applied"
    assert len(rig.router.writes) == 1


async def test_a_router_that_rewrites_the_new_row_in_the_longer_form_still_reads_back(rig_for):
    rig = await rig_for(state(""))

    def longer(fields: dict[str, str]) -> None:
        rig.router.saves = False
        rig.router.nvram["vts_rulelist"] = fields["vts_rulelist"] + ">"

    rig.router.on_write = longer
    assert (await rig.confirm(TOOL, **ADD))["status"] == "applied"


# --- how the server seals a person's yes -----------------------------------------------------------------------------


async def test_the_server_seals_a_yes_with_the_shared_policy(rig_for):
    rig = await rig_for()
    server = build_server(rig.ctx.config, context=rig.ctx)
    boundary = [m for m in server._lowlevel_server.middleware if isinstance(m, RequestStateBoundary)]
    assert len(boundary) == 1
    security = boundary[0]._security
    assert security.bind_principal is remote.caller_principal and security.ttl == remote.CONFIRM_TIMEOUT


async def test_the_same_preview_asked_again_is_asked_and_answered(rig_for):
    asked: list[str] = []
    rig = await rig_for(asked=asked)
    for _ in range(2):
        assert (await rig.call(TOOL, **ADD))["status"] == "preview"
    assert len(asked) == 2


async def test_a_yes_from_one_caller_is_not_accepted_from_another(rig_for):
    rig = await rig_for()
    server = build_server(rig.ctx.config, context=rig.ctx)
    async with running(automation_cfg(), [], server=server) as base:
        mine = http_client(base, token(email="user@example.com"), mode="2026-07-28", elicitation_callback=say_yes)
        theirs = http_client(base, token(email="other@example.com"), mode="2026-07-28", elicitation_callback=say_yes)
        async with mine, theirs:
            preview = (await mine.call_tool(TOOL, ADD)).structured_content
            assert preview is not None
            args = {**ADD, "confirm_token": preview["confirm_token"]}
            first = await mine.session.call_tool(TOOL, args, allow_input_required=True)
            assert isinstance(first, InputRequiredResult) and first.input_requests
            (key,) = first.input_requests
            yes = {key: ElicitResult(action="accept", content={"confirm": True})}
            retry: dict[str, Any] = {
                "input_responses": yes,
                "request_state": first.request_state,
                "allow_input_required": True,
            }
            with pytest.raises(MCPError, match="Invalid or expired requestState"):
                await theirs.session.call_tool(TOOL, args, **retry)
            assert rig.router.writes == []
            done = await mine.session.call_tool(TOOL, args, **retry)
            assert done.structured_content is not None and done.structured_content["status"] == "applied"
    assert len(rig.router.writes) == 1
