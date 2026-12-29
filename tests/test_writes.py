"""The write framework (plan row H1, spec section 11), proved with a write tool that exists only in the tests
(``writeprobe.py``) against a fake router that can be written to (``writedata.py``). No real router, no LAN."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
from dataclasses import replace

import pytest
from asusrouter.modules.endpoint import AREndpoint, build_push_request, get_endpoint_request_type
from asusrouter.modules.service.action import build_service_request
from mcp import Client

from asusrouter_mcp import logsafe, server, writes
from asusrouter_mcp.allowlist import READ_ENDPOINTS, READ_NVRAM_KEYS
from asusrouter_mcp.client import RouterClient
from asusrouter_mcp.config import load_config
from asusrouter_mcp.confirm import MAX_PENDING, TOKEN_TTL, Confirmations, digest
from asusrouter_mcp.context import AppContext, make_context
from asusrouter_mcp.errors import (
    ConfirmTokenExpired,
    ConfirmTokenMismatch,
    ConfirmTokenUnknown,
    ConfirmTokenUsed,
    NotAllowed,
    WriteRefused,
    WritesDisabled,
)
from asusrouter_mcp.writes import Change, Plan, WriteAction, WriteAllowlist, WritingClient, _accepted, make_writes

from . import writeprobe
from .writedata import WRITE_ENDPOINT, error_text

pytestmark = pytest.mark.anyio

FULL = {
    "ASUSROUTER_HOST": "router.example.com",
    "ASUSROUTER_USERNAME": "admin",
    "ASUSROUTER_PASSWORD": "s3cret-pw",
    "ASUSROUTER_TLS_SHA256": "ab" * 32,
}
ON = {**FULL, "ASUSROUTER_ENABLE_WRITES": "true"}
BOTH = {**ON, "ASUSROUTER_ENABLE_DISRUPTIVE": "true"}
TOOL = writeprobe.TOOL
JOLT = writeprobe.JOLT_TOOL
MAC = "AA:BB:CC:00:00:02"
OFF_STATE = {"probe_val": "0"}
SENT = {"action_mode": "apply", "rc_service": "start_probe", "probe_note": "0", "probe_val": "1"}


async def names(env) -> list[str]:
    async with Client(server.build_server(load_config(env))) as c:
        return [t.name for t in (await c.list_tools()).tools]


# --- off by default: no tool, no write path ------------------------------------------------------------------------


@pytest.mark.parametrize("extra", [{}, {"ASUSROUTER_ENABLE_WRITES": "false"}, {"ASUSROUTER_ENABLE_DISRUPTIVE": "true"}])
async def test_without_the_flag_there_is_no_write_tool_and_no_write_path(probe, extra):
    env = {**FULL, **extra}
    assert await names(env) == list(server.TOOL_ORDER)
    ctx = make_context(load_config(env))
    assert ctx.writes is None
    client = ctx.data.client
    assert type(client) is RouterClient
    assert not hasattr(client, "apply") and not hasattr(client, "read_state") and not hasattr(client, "_writes")
    with pytest.raises(KeyError):
        client._method(WRITE_ENDPOINT)  # it cannot address the endpoint at all
    assert server.build_server(load_config(env)).instructions == server.INSTRUCTIONS


def test_without_the_flag_the_write_modules_are_not_even_imported():
    code = (
        "import sys\n"
        "from asusrouter_mcp.config import load_config\n"
        "from asusrouter_mcp.server import build_server\n"
        f"build_server(load_config({FULL!r}))\n"
        "print([m for m in sys.modules if m.startswith('asusrouter_mcp.') and ('confirm' in m or 'write' in m)])\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout
    assert out.strip() == "['asusrouter_mcp.write_tools']"  # the empty registry, which imports nothing


def test_the_write_path_refuses_to_be_built_without_the_flag():
    with pytest.raises(WritesDisabled):
        make_writes(load_config(FULL), [writeprobe.SET])


async def test_a_write_tool_without_a_write_path_refuses(sim_router, probe):
    # Not reachable through build_server; the check is there in case a tool is ever registered some other way.
    sim = await sim_router("healthy")
    config = replace(load_config(ON), host="127.0.0.1")
    async with Client(server.build_server(config, context=AppContext(config, sim.data))) as c:
        result = await c.call_tool(TOOL, {"on": True})
    assert result.is_error and error_text(result).startswith("writes_disabled: ")
    assert WRITE_ENDPOINT not in sim.router.endpoints


async def test_with_the_flag_and_no_router_settings_a_write_tool_is_not_configured(probe):
    async with Client(server.build_server(load_config({"ASUSROUTER_ENABLE_WRITES": "true"}))) as c:
        result = await c.call_tool(TOOL, {"on": True})
    assert result.is_error and error_text(result).startswith("not_configured: ")


async def test_the_flags_register_the_tools_after_the_read_tools(probe):
    assert await names(ON) == [*server.TOOL_ORDER, TOOL]
    assert await names(BOTH) == [*server.TOOL_ORDER, TOOL, JOLT]
    assert server.build_server(load_config(ON)).instructions == server.WRITE_INSTRUCTIONS


def test_the_disruptive_action_is_on_the_allowlist_only_with_both_flags(probe):
    assert set(make_context(load_config(ON)).writes._allowlist.actions) == {"probe.set"}
    assert set(make_context(load_config(BOTH)).writes._allowlist.actions) == {"probe.set", "probe.jolt"}
    with pytest.raises(ValueError, match="ASUSROUTER_ENABLE_DISRUPTIVE"):
        WriteAllowlist([writeprobe.JOLT])


@pytest.mark.parametrize("env_name", ["off", "on"])
async def test_the_read_tools_ask_the_router_only_what_the_read_allowlist_names(env_name, probe, write_rig, sim_router):
    if env_name == "on":
        rig = await write_rig(nvram=OFF_STATE)
        router, client = rig.router, rig.client
        for tool in server.TOOL_ORDER:
            assert not (await client.call_tool(tool, {})).is_error
    else:
        sim = await sim_router("healthy")
        router = sim.router
        config = load_config(FULL)
        async with Client(server.build_server(config, context=AppContext(config, sim.data))) as c:
            for tool in server.TOOL_ORDER:
                assert not (await c.call_tool(tool, {})).is_error
    assert set(router.endpoints) <= READ_ENDPOINTS
    hooks = "".join(r.payload for r in router.requests if r.endpoint == "appGet.cgi")
    assert "probe_val" not in hooks and "nvram_get(productid)" in hooks
    # One request per source, and one login (and one logout): enabling writes adds none.
    assert len([e for e in router.endpoints if e != "Logout.asp"]) == 1 + 9


async def test_status_says_whether_the_router_can_be_changed(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    limits = (await rig.call("asusrouter_get_status"))["limitations"]
    assert not any("read-only" in text for text in limits) and any("confirm_token" in text for text in limits)


# --- the write allowlist: named actions with fixed templates ----------------------------------------------------


def allow(*actions: WriteAction, disruptive: bool = False) -> WriteAllowlist:
    return WriteAllowlist(actions, disruptive=disruptive)


def test_the_request_is_the_template_as_compact_json():
    # ASSUMPTION AR-018: the mode, the service, then the fields, every value as text.
    writes_ = allow(writeprobe.SET)
    body = writes_.build(writeprobe.SET, {"probe_val": "1"})
    assert body == '{"action_mode":"apply","rc_service":"start_probe","probe_note":"0","probe_val":"1"}'
    checked = {"action_mode": "apply", "rc_service": "start_probe"}
    checked |= writes_.fields(writeprobe.SET, {"probe_val": "1"})
    assert body == json.dumps(checked, separators=(",", ":")) and json.loads(body) == checked == SENT


def test_the_endpoint_the_method_and_the_body_are_the_installed_librarys():
    # ASSUMPTION AR-018: read from 2.0.3. A version that sends something else fails here.
    assert writes.WRITE_ENDPOINT == AREndpoint.PUSH_DATA.value == WRITE_ENDPOINT
    method = get_endpoint_request_type(AREndpoint.PUSH_DATA).value.upper()
    assert method == WritingClient._method(WRITE_ENDPOINT) == "POST"
    arguments = {k: v for k, v in SENT.items() if k not in ("rc_service", "action_mode")}
    theirs = build_service_request(SENT["rc_service"], arguments=arguments)
    assert allow(writeprobe.SET).build(writeprobe.SET, {"probe_val": "1"}) == theirs
    jolt = allow(writeprobe.JOLT, disruptive=True).build(writeprobe.JOLT, {"probe_list": MAC})
    assert jolt == build_push_request("probe_jolt", {"probe_list": MAC})


def test_a_mode_without_a_service_sends_no_service():
    body = allow(writeprobe.JOLT, disruptive=True).build(writeprobe.JOLT, {"probe_list": MAC})
    assert body == json.dumps({"action_mode": "probe_jolt", "probe_list": MAC}, separators=(",", ":"))


@pytest.mark.parametrize(
    "params",
    [
        {},  # nothing: for a reboot, the difference between one node and the whole mesh
        {"probe_val": "2"},
        {"probe_val": "1\n"},
        {"probe_val": 1},
        {"probe_val": "1", "probe_note": "1"},  # a constant is not the caller's to set
        {"probe_val": "1", "rc_service": "start_other"},
        {"probe_val": "1", "action_mode": "other"},
        {"probe_val": "1", "extra": "1"},
        {"other": "1"},
    ],
)
def test_only_the_exact_parameters_pass(params):
    with pytest.raises(NotAllowed) as info:
        allow(writeprobe.SET).build(writeprobe.SET, params)
    assert "Nothing was sent" in str(info.value)


def test_an_action_that_was_not_declared_is_refused_even_under_a_declared_name():
    twin = WriteAction(name="probe.set", service="start_other", params={"probe_val": r".*"})
    with pytest.raises(NotAllowed):
        allow(writeprobe.SET).build(twin, {"probe_val": "1"})
    with pytest.raises(NotAllowed):
        allow().build(writeprobe.SET, {"probe_val": "1"})


@pytest.mark.parametrize(
    "value", ["a'b", 'a"b', "a\\b", "a\nb", "a;b", "a&b", "a|b", "$(a)", "`a`", "a%27", "é", "x" * 9000]
)
def test_no_pattern_can_let_through_a_character_that_could_break_out(value):
    loose = WriteAction(name="loose", service="start_probe", params={"probe_val": r"(?s).*"})
    with pytest.raises(NotAllowed) as info:
        allow(loose).build(loose, {"probe_val": value})
    assert value not in str(info.value)  # the field is named, never the value


@pytest.mark.parametrize(
    "bad",
    [
        {"name": " "},
        {"service": "start_probe; reboot"},
        {"service": "start probe"},
        {"service": ""},
        {"service": None},  # with the mode "apply"
        {"service": None, "mode": "probe_jolt", "params": {}, "fixed": {}},  # no stated target
        {"mode": "apply now"},
        {"mode": ""},
        {"params": {"rc_service": r"\w+"}},
        {"params": {"action_mode": r"\w+"}},
        {"params": {"probe val": r"\w+"}},
        {"params": {"probe_val": "["}},
        {"fixed": {"rc_service": "x"}},
        {"fixed": {"probe_val": "0"}},  # both fixed and a parameter
        {"fixed": {"probe_note": "a'b"}},
        {"params": {"wl0_wpa_psk": r"\w+"}},
        {"fixed": {"http_passwd": "x"}},
        {"params": {"http_username": r"\w+"}},
        {"reads": ("wl0_wpa_psk",)},
        {"reads": ("a);nvram_get(b",)},
        {"read_back": (-1.0,)},
        {"read_back": (20.0, 20.0)},
    ],
)
def test_a_template_that_breaks_a_rule_cannot_exist(bad):
    good = {"name": "x", "service": "start_probe", "params": {"probe_val": r"[01]"}}
    WriteAction(**good)
    with pytest.raises((ValueError, __import__("re").error)):
        WriteAction(**{**good, **bad})


@pytest.mark.parametrize(
    "service", ["restart_probe 3", "start_probe;restart_probe 12", "restart_probe 3;start_probe", "start_probe"]
)
def test_a_service_may_carry_one_constant_number(service):
    # As the library spells it (asusrouter 2.0.3, modules/service/action.py service_with_arg): "restart_sdn 3".
    action = WriteAction(name="x", service=service, params={"probe_val": r"[01]"})
    body = allow(action).build(action, {"probe_val": "1"})
    assert json.loads(body) == {"action_mode": "apply", "rc_service": service, "probe_val": "1"}
    assert body == build_service_request(service, arguments={"probe_val": "1"})


@pytest.mark.parametrize(
    "service",
    [
        "start_probe other",  # a word is not a number
        "start_probe 3 4",
        "start_probe  3",
        "start_probe 3 ",
        " start_probe",
        "start_probe -1",
        "start_probe 1.5",
        "start_probe 1000",
        "start_probe 3\n",
        "start_probe\t3",
        "start_probe 3; start_other",
        "start_probe 3;",
        ";start_probe 3",
        "start_probe 3&&start_other",
        "start_probe $3",
        "start_probe \u0663",  # a digit, but not an ASCII one
        "3 start_probe",
        "start_probe {idx}",
    ],
)
def test_a_service_carries_nothing_else(service):
    with pytest.raises(ValueError, match="plain words"):
        WriteAction(name="x", service=service, params={"probe_val": r"[01]"})


def test_the_number_of_a_service_is_part_of_the_template():
    three = WriteAction(name="x", service="restart_probe 3", params={"probe_val": r"[01]"})
    for four in (replace(three, service="restart_probe 4"), replace(three, service="restart_probe")):
        with pytest.raises(NotAllowed):
            allow(three).build(four, {"probe_val": "1"})
    assert _accepted("restart_probe 3", {"run_service": "restart_probe 3"}) is True
    assert _accepted("restart_probe 3", {"run_service": "restart_probe 4"}) is False


def test_a_template_cannot_be_edited_after_it_is_made():
    given = {"probe_val": r"[01]"}
    action = WriteAction(name="x", service="start_probe", params=given)
    given["probe_val"] = r".*"
    assert action.params == {"probe_val": r"[01]"}
    with pytest.raises(TypeError):
        action.params["probe_val"] = r".*"  # type: ignore[index]
    with pytest.raises(TypeError):
        allow(action).actions["y"] = action  # type: ignore[index]


def test_two_actions_cannot_share_a_name():
    with pytest.raises(ValueError, match="two write actions"):
        allow(writeprobe.SET, replace(writeprobe.SET, service="start_other"))


def test_state_reads_are_a_list_of_their_own():
    a = allow(writeprobe.SET)
    assert a.build_state_read(["probe_val"]) == "hook=nvram_get(probe_val)"
    assert "probe_val" not in READ_NVRAM_KEYS  # enabling writes does not widen the read allowlist
    for keys in ([], ["productid"], ["probe_note"], ["wl0_wpa_psk"], ["probe_val", "x"], ["probe_val);reboot("]):
        with pytest.raises(NotAllowed):
            a.build_state_read(keys)


def test_the_write_client_adds_two_methods_and_no_generic_one():
    def public(cls):
        return {name for name in dir(cls) if not name.startswith("_")}

    assert public(WritingClient) - public(RouterClient) == {"apply", "read_state"}
    assert public(writes.Writes) == {"run"}
    assert public(WriteAllowlist) == {"build", "build_state_read", "fields"}


# --- preview ------------------------------------------------------------------------------------------------------


async def test_a_preview_changes_nothing_and_says_everything(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    preview = await rig.call(TOOL, on=True)
    token = preview.pop("confirm_token")
    assert preview.pop("generated_at").endswith("Z")
    assert preview == {
        "system": "default",
        "stale": False,
        "status": "preview",
        "message": "Nothing has changed yet. To make this change, call again with the same arguments and this "
        "confirm_token.",
        "current": {"probe": "off"},
        "changes": [{"setting": "probe", "before": "off", "after": "on"}],
        "effect": "The probe lights up. Nothing else changes.",
        "request": {"service": "start_probe", "probe_note": "0", "probe_val": "1"},
        "expires_in_seconds": 120,
    }
    assert len(token) >= 40 and rig.router.writes == [] and WRITE_ENDPOINT not in rig.router.endpoints


async def test_every_preview_reads_the_router_again(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    assert (await rig.call(TOOL, on=True))["current"] == {"probe": "off"}
    rig.router.nvram["probe_val"] = "7"  # no time has passed: a cached answer would still say off
    assert (await rig.call(TOOL, on=True))["current"] == {"probe": "unknown"}


async def test_nothing_to_change_gives_no_token_and_sends_nothing(probe, write_rig):
    rig = await write_rig(nvram={"probe_val": "1"})
    answer = await rig.call(TOOL, on=True)
    assert answer["status"] == "no_change" and answer["current"] == {"probe": "on"}
    assert "confirm_token" not in answer and answer["changes"] == [] and answer["request"] == {}
    assert rig.router.writes == []


async def test_a_state_that_cannot_be_read_is_an_error_not_a_guess(probe, write_rig):
    rig = await write_rig()  # the router does not know the key: 404
    assert (await rig.error(TOOL, on=True)).startswith("parse_failed: ")
    rig.router.responses["appGet.cgi?hook=nvram_get(probe_val)"] = "{}"
    assert (await rig.error(TOOL, on=True)).startswith("parse_failed: ")
    assert rig.router.writes == []


# --- confirm ------------------------------------------------------------------------------------------------------


async def test_confirming_sends_the_previewed_request_once_and_reads_back(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    done = await rig.confirm(TOOL, on=True)
    assert done["status"] == "applied" and done["current"] == {"probe": "on"}
    assert done["changes"] == [{"setting": "probe", "before": "off", "after": "on"}]
    assert done["request"] == {"service": "start_probe", "probe_note": "0", "probe_val": "1"}
    assert "confirm_token" not in done
    assert rig.router.writes == [SENT]
    sent = [r for r in rig.router.requests if r.endpoint == WRITE_ENDPOINT]
    assert len(sent) == 1 and sent[0].method == "POST" and sent[0].payload == json.dumps(SENT, separators=(",", ":"))
    # The order: preview read, confirm re-read, the write, the read-back. On one session.
    assert rig.router.endpoints == ["login.cgi", "appGet.cgi", "appGet.cgi", WRITE_ENDPOINT, "appGet.cgi"]


async def test_a_token_works_once(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    token = (await rig.call(TOOL, on=True))["confirm_token"]
    await rig.call(TOOL, on=True, confirm_token=token)
    rig.router.nvram["probe_val"] = "0"  # back to exactly the state the token was issued for
    assert (await rig.error(TOOL, on=True, confirm_token=token)).startswith("confirm_token_used: ")
    assert len(rig.router.writes) == 1


async def test_two_calls_with_one_token_make_one_change(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    token = (await rig.call(TOOL, on=True))["confirm_token"]
    rig.router.saves = False  # so that the second would find the same state again
    args = {"on": True, "confirm_token": token}
    results = await asyncio.gather(*(rig.client.call_tool(TOOL, args) for _ in range(3)))
    assert sorted(r.is_error for r in results) == [False, True, True]
    assert len(rig.router.writes) == 1


@pytest.mark.parametrize(("waited", "works"), [(TOKEN_TTL - 1, True), (TOKEN_TTL, False), (TOKEN_TTL * 1.5, False)])
async def test_a_token_is_good_for_two_minutes(probe, write_rig, waited, works):
    assert TOKEN_TTL == 120
    rig = await write_rig(nvram=OFF_STATE)
    token = (await rig.call(TOOL, on=True))["confirm_token"]
    rig.clock.advance(waited)
    if works:
        assert (await rig.call(TOOL, on=True, confirm_token=token))["status"] == "applied"
    else:
        assert (await rig.error(TOOL, on=True, confirm_token=token)).startswith("confirm_token_expired: ")
        assert rig.router.writes == []


async def test_a_token_is_bound_to_the_arguments_and_a_wrong_use_spends_it(probe, write_rig):
    rig = await write_rig(nvram={"probe_val": "7"})  # neither on nor off, so either argument has a change to make
    token = (await rig.call(TOOL, on=True))["confirm_token"]
    assert (await rig.error(TOOL, on=False, confirm_token=token)).startswith("confirm_token_mismatch: ")
    assert (await rig.error(TOOL, on=True, confirm_token=token)).startswith("confirm_token_used: ")
    assert rig.router.writes == []


async def test_a_token_is_bound_to_the_tool(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE, disruptive=True)
    token = (await rig.call(TOOL, on=True))["confirm_token"]
    assert (await rig.error(JOLT, mac=MAC, confirm_token=token)).startswith("confirm_token_mismatch: ")
    assert rig.router.writes == []


@pytest.mark.parametrize("token", ["", "yes", "confirm-" + "A" * 32, "é" * 50, "x" * 100_000])
async def test_a_made_up_token_is_refused_before_the_router_is_asked(probe, write_rig, token):
    rig = await write_rig(nvram=OFF_STATE)
    error = await rig.error(TOOL, on=True, confirm_token=token)
    assert error.startswith("confirm_token_unknown: ") and (not token or token not in error)
    assert rig.router.requests == []


async def test_a_changed_state_is_refused_with_a_new_preview(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    token = (await rig.call(TOOL, on=True))["confirm_token"]
    rig.router.nvram["probe_val"] = "7"
    refused = await rig.call(TOOL, on=True, confirm_token=token)
    assert refused["status"] == "state_changed" and refused["current"] == {"probe": "unknown"}
    assert rig.router.writes == []
    assert refused["confirm_token"] != token and refused["expires_in_seconds"] == 120
    assert (await rig.error(TOOL, on=True, confirm_token=token)).startswith("confirm_token_used: ")
    assert (await rig.call(TOOL, on=True, confirm_token=refused["confirm_token"]))["status"] == "applied"


async def test_a_state_that_became_what_was_asked_for_needs_no_change(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    token = (await rig.call(TOOL, on=True))["confirm_token"]
    rig.router.nvram["probe_val"] = "1"
    assert (await rig.call(TOOL, on=True, confirm_token=token))["status"] == "no_change"
    assert rig.router.writes == []


async def test_the_token_covers_raw_values_the_preview_does_not_show(probe, write_rig):
    # 7 and 8 both show as "unknown". The token is bound to what was read, not only to what was displayed.
    rig = await write_rig(nvram={"probe_val": "7"})
    token = (await rig.call(TOOL, on=True))["confirm_token"]
    rig.router.nvram["probe_val"] = "8"
    assert (await rig.call(TOOL, on=True, confirm_token=token))["status"] == "state_changed"


@pytest.mark.parametrize("part", ["current", "params", "changes", "effect"])
async def test_the_token_covers_every_part_of_the_plan(probe, write_rig, monkeypatch, part):
    rig = await write_rig(nvram={"probe_val": "7"})
    token = (await rig.call(TOOL, on=True))["confirm_token"]
    other = {
        "current": {"probe": "unknown", "clients": ["node-1"]},
        "params": {"probe_val": "0"},
        "changes": [Change("probe", "unknown", "brighter")],
        "effect": "Something else.",
    }
    plan = probe.plan_probe

    async def changed(fresh, on):
        return replace(await plan(fresh, on), **{part: other[part]})

    monkeypatch.setattr(probe, "plan_probe", changed)
    assert (await rig.call(TOOL, on=True, confirm_token=token))["status"] == "state_changed"
    assert rig.router.writes == []


# --- what is reported after a change ----------------------------------------------------------------------------


async def test_a_change_that_does_not_show_is_reported_as_not_applied(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    rig.router.saves = False
    done = await rig.confirm(TOOL, on=True)
    assert done["status"] == "not_applied" and done["current"] == {"probe": "off"}
    assert rig.clock.slept == [1.0, 3.0, 6.0]  # it waited for it, and then said so
    assert len(rig.router.writes) == 1


async def test_a_slow_change_is_seen_by_a_later_read_back(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    rig.router.saves = False
    rig.router.answer = {"run_service": "start_probe", "restart_needed_time": "8"}
    sleep = rig.clock.sleep

    async def slow(seconds):
        await sleep(seconds)
        if len(rig.clock.slept) == 2:
            rig.router.nvram["probe_val"] = "1"

    rig.ctx.writes._sleep = slow
    done = await rig.confirm(TOOL, on=True)
    assert done["status"] == "applied" and done["router_needs_seconds"] == 8 and rig.clock.slept == [1.0, 3.0]


@pytest.mark.parametrize(
    ("answer", "accepted"),
    [
        ({"run_service": "start_probe"}, True),
        ({"run_service": "something_else"}, False),
        ({"run_service": ";start_probe;"}, True),  # 2.0.3 ignores the outer separators
        ({"run_service": "start_probe", "modify": "0"}, True),  # taken, and the value was already so
        ({"run_service": "start_probe;start_other"}, False),
        ({"modify": "0"}, False),
        ({"modify": 0, "run_service": ""}, False),
        ({"modify": False}, False),
        ({"error_status": "9"}, False),
        ("<html><script>top.location.href='/Main_Login.asp';</script></html>", False),
        # No service named, and no plain no: the two versions of the library disagree, so this says neither.
        ({"modify": "1"}, None),
        ({"run_service": ""}, None),
        ({"run_service": None}, None),
        ({"id": "7"}, None),
        ("not json", None),
        ("[]", None),
    ],
)
async def test_the_read_back_decides_not_the_answer(probe, write_rig, caplog, answer, accepted):
    caplog.set_level(logging.INFO)
    rig = await write_rig(nvram=OFF_STATE)
    rig.router.answer = answer
    assert (await rig.confirm(TOOL, on=True))["status"] == "applied"  # it was saved, whatever the answer said
    assert f"(accepted: {accepted})" in caplog.text


async def test_a_refusal_is_said_to_be_one(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    rig.router.saves, rig.router.answer = False, {"modify": "0"}
    done = await rig.confirm(TOOL, on=True)
    assert done["status"] == "not_applied" and "refused" in done["message"]


@pytest.mark.parametrize("answer", [{"modify": "1"}, {"run_service": ""}, {"id": "7"}, "not json"])
async def test_an_answer_that_says_neither_is_not_called_a_refusal(probe, write_rig, answer):
    rig = await write_rig(nvram=OFF_STATE)
    rig.router.saves, rig.router.answer = False, answer
    done = await rig.confirm(TOOL, on=True)
    assert done["status"] == "not_applied" and "refused" not in done["message"]


async def test_a_mode_without_a_service_is_not_refused_by_what_it_leaves_out(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE, disruptive=True)
    client = rig.ctx.data.client
    for answer, accepted in (({"modify": "0"}, None), ({"modify": "1"}, None), ({"error_status": "9"}, False)):
        rig.router.answer = answer
        assert (await client.apply(writeprobe.JOLT, {"probe_list": MAC})).accepted is accepted


async def test_a_lost_answer_is_unconfirmed_and_never_sent_again(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    rig.router.drops = True
    done = await rig.confirm(TOOL, on=True)
    assert done["status"] == "unconfirmed" and "do not repeat it blindly" in done["message"]
    assert len(rig.router.writes) == 1  # and the client is backing off, so nothing could be read back


@pytest.mark.parametrize("mode", ["json", "html"])
async def test_a_write_met_by_an_expired_session_is_not_repeated(probe, write_rig, mode):
    rig = await write_rig(nvram=OFF_STATE)
    rig.router.expired_mode = mode
    rig.router.expire_token_after = 2  # the preview's read and the re-read; the write is one too many
    done = await rig.confirm(TOOL, on=True)
    assert rig.router.endpoints.count(WRITE_ENDPOINT) == 1 and rig.router.writes == []
    assert done["status"] == "not_applied" and done["current"] == {"probe": "off"}  # read on a new session


async def test_a_router_gone_before_the_change_is_an_error_and_the_token_is_spent(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    token = (await rig.call(TOOL, on=True))["confirm_token"]
    await rig.router.stop()
    assert (await rig.error(TOOL, on=True, confirm_token=token)).startswith("unreachable: ")
    assert (await rig.error(TOOL, on=True, confirm_token=token)).startswith("confirm_token_used: ")


async def test_apply_raises_only_when_nothing_was_sent(probe, write_rig, clock):
    rig = await write_rig(nvram=OFF_STATE)
    client = rig.ctx.data.client
    await client.login()
    await rig.router.stop()
    # An open connection that broke: the request may have got out, so this is an answer, not an error.
    assert await client.apply(writeprobe.SET, {"probe_val": "1"}) == (None, None)
    clock.advance(60)
    await client._session.close()
    with pytest.raises(Exception, match="Could not connect"):
        await client.apply(writeprobe.SET, {"probe_val": "1"})
    assert client.state.backing_off_until is not None


async def test_refused_credentials_in_the_answer_stop_the_client(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    rig.router.answer = {"error_status": "3"}
    assert (await rig.confirm(TOOL, on=True))["status"] == "unconfirmed"
    assert rig.ctx.data.client.state.stopped == "credentials_refused"


async def test_a_bug_after_the_change_does_not_hide_that_it_was_sent(probe, write_rig, monkeypatch):
    rig = await write_rig(nvram=OFF_STATE)
    token = (await rig.call(TOOL, on=True))["confirm_token"]
    plan = probe.plan_probe

    async def broken(fresh, on):
        if rig.router.writes:
            raise RuntimeError("boom")
        return await plan(fresh, on)

    monkeypatch.setattr(probe, "plan_probe", broken)
    assert (await rig.call(TOOL, on=True, confirm_token=token))["status"] == "unconfirmed"


async def test_a_bug_while_reading_the_answer_does_not_hide_that_it_was_sent(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    rig.router.answer = "[" * 200_000  # nested past what the JSON reader takes
    done = await rig.confirm(TOOL, on=True)
    assert done["status"] == "applied" and len(rig.router.writes) == 1


async def test_the_cached_answers_are_dropped_after_a_change(probe, write_rig):
    rig = await write_rig(nvram=OFF_STATE)
    await rig.call("asusrouter_get_wifi")
    before = len(rig.router.requests)
    await rig.call("asusrouter_get_wifi")
    assert len(rig.router.requests) == before
    await rig.call(TOOL, on=True)  # a preview leaves the cache alone
    await rig.call("asusrouter_get_wifi")
    assert len(rig.router.requests) == before + 1
    await rig.confirm(TOOL, on=True)
    before = len(rig.router.requests)
    await rig.call("asusrouter_get_wifi")
    assert len(rig.router.requests) == before + 2  # its two sources, though they are good for five minutes


async def test_an_action_with_no_read_back_says_unconfirmed(probe, write_rig):
    rig = await write_rig(disruptive=True)
    done = await rig.confirm(JOLT, mac=MAC)
    assert done["status"] == "unconfirmed" and done["request"] == {"probe_list": MAC}
    assert "in a few minutes" in done["message"] and rig.clock.slept == []
    assert rig.router.writes == [{"probe_list": MAC, "action_mode": "probe_jolt"}]


async def test_changes_are_made_one_at_a_time(probe, write_rig):
    rig = await write_rig(nvram={"probe_val": "7"})
    on = (await rig.call(TOOL, on=True))["confirm_token"]
    off = (await rig.call(TOOL, on=False))["confirm_token"]
    both = await asyncio.gather(rig.call(TOOL, on=True, confirm_token=on), rig.call(TOOL, on=False, confirm_token=off))
    # The second one re-reads after the first is done, and finds the state changed under it.
    assert sorted(b["status"] for b in both) == ["applied", "state_changed"]
    assert len(rig.router.writes) == 1


# --- the deny rule, and logs -------------------------------------------------------------------------------------


async def test_a_secret_shaped_key_never_reaches_an_answer(probe, write_rig, monkeypatch):
    rig = await write_rig(nvram=OFF_STATE)
    plan = probe.plan_probe

    async def leaky(fresh, on):
        found = await plan(fresh, on)
        return replace(found, current={**found.current, "wl0_wpa_psk": "hunter2", "admin_password": "hunter2"})

    monkeypatch.setattr(probe, "plan_probe", leaky)
    preview = await rig.call(TOOL, on=True)
    done = await rig.call(TOOL, on=True, confirm_token=preview["confirm_token"])
    assert "hunter2" not in json.dumps([preview, done])
    assert preview["current"] == {"probe": "off"} and done["current"] == {"probe": "on"}


async def test_a_plan_that_names_a_secret_as_what_changes_is_refused(probe, write_rig, monkeypatch):
    rig = await write_rig(nvram=OFF_STATE)

    async def plan(fresh, on):
        return Plan({}, probe.SET, {"probe_val": "1"}, [Change("wl0_wpa_psk", "hunter2", "hunter3")], "It changes.")

    monkeypatch.setattr(probe, "plan_probe", plan)
    error = await rig.error(TOOL, on=True)
    assert error.startswith("not_allowed: ") and "hunter" not in error


async def test_a_preview_never_offers_what_could_not_be_sent(probe, write_rig, monkeypatch):
    rig = await write_rig(nvram=OFF_STATE)

    async def plan(fresh, on):
        return Plan({}, probe.SET, {"probe_val": "it's"}, [Change("probe", "off", "on")], "It changes.")

    monkeypatch.setattr(probe, "plan_probe", plan)
    error = await rig.error(TOOL, on=True)
    assert error.startswith("not_allowed: ") and "it's" not in error


@pytest.mark.parametrize("missing", [{"changes": []}, {"effect": " "}])
async def test_a_plan_that_does_not_explain_itself_gets_no_token(probe, write_rig, monkeypatch, missing):
    rig = await write_rig(nvram=OFF_STATE)
    plan = probe.plan_probe

    async def silent(fresh, on):
        return replace(await plan(fresh, on), **missing)

    monkeypatch.setattr(probe, "plan_probe", silent)
    assert "Error executing tool" in await rig.error(TOOL, on=True)


async def test_a_tools_own_refusal_reaches_the_caller(probe, write_rig, monkeypatch):
    rig = await write_rig(nvram=OFF_STATE)

    async def refuse(fresh, on):
        raise WriteRefused("That rule already exists. Nothing was changed.")

    monkeypatch.setattr(probe, "plan_probe", refuse)
    assert await rig.error(TOOL, on=True) == "write_refused: That rule already exists. Nothing was changed."


@pytest.mark.parametrize("redacted", [True, False])
async def test_no_log_line_carries_a_token_an_argument_a_value_or_a_credential(probe, write_rig, caplog, redacted):
    caplog.set_level(logging.DEBUG)
    rig = await write_rig(nvram={"probe_val": "0"}, disruptive=True)
    tokens = []
    for tool, args in ((TOOL, {"on": True}), (JOLT, {"mac": MAC})):
        token = (await rig.call(tool, **args))["confirm_token"]
        tokens.append(token)
        await rig.call(tool, **args, confirm_token=token)
        await rig.error(tool, **args, confirm_token=token)
    ours = [r for r in caplog.records if r.name.startswith("asusrouter_mcp")]
    assert any("sending probe.set" in r.getMessage() for r in ours)
    for record in ours:
        for secret in (*tokens, MAC, "probe_val", "probe_list", rig.router.password):
            assert secret not in record.getMessage()
    # Whatever a library logs at debug level goes through the redacting formatter, which knows the token's shape.
    formatter = logsafe.RedactingFormatter("%(message)s") if redacted else None
    lines = [formatter.format(r) if formatter else logsafe.redact_secrets(r.getMessage()) for r in caplog.records]
    assert not any(token in line for token in tokens for line in lines)


# --- the confirm tokens on their own ----------------------------------------------------------------------------


def test_tokens_are_random_and_only_their_hash_is_kept(clock):
    c = Confirmations(clock)
    tokens = {c.issue("t", {}, "s") for _ in range(10)}
    assert len(tokens) == 10
    kept = repr(vars(c))
    assert not any(token in kept for token in tokens)


def test_a_token_in_any_log_line_is_masked_even_without_redaction():
    # In a process of its own: other tests clear the patterns modules registered when they were imported.
    code = (
        "from asusrouter_mcp import confirm, logsafe\n"
        "token = confirm.Confirmations().issue('t', {}, 's')\n"
        "line = f'calling with {{\\'confirm_token\\': {token}, on: true}}'\n"
        "for text in (logsafe.redact(line), logsafe.redact_secrets(line)):\n"
        "    assert token not in text and token[-8:] not in text and '[confirm token redacted]' in text, text\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_redeeming_returns_the_state_the_token_was_issued_for(clock):
    c = Confirmations(clock)
    token = c.issue("t", {"b": 1, "a": None}, "seen")
    assert c.redeem(token, "t", {"a": None, "b": 1}) == "seen"
    with pytest.raises(ConfirmTokenUsed):
        c.redeem(token, "t", {"a": None, "b": 1})


@pytest.mark.parametrize("args", [{}, {"a": 2}, {"a": "1"}, {"a": 1.5}, {"a": 1, "b": None}])
def test_arguments_are_compared_exactly(clock, args):
    c = Confirmations(clock)
    with pytest.raises(ConfirmTokenMismatch):
        c.redeem(c.issue("t", {"a": 1}, "s"), "t", args)


def test_an_old_token_is_expired_then_forgotten(clock):
    c = Confirmations(clock)
    first, second = c.issue("t", {}, "s"), c.issue("t", {}, "s")
    clock.advance(TOKEN_TTL)
    with pytest.raises(ConfirmTokenExpired):
        c.redeem(first, "t", {})
    clock.advance(TOKEN_TTL * 2)
    c.issue("t", {}, "s")
    with pytest.raises(ConfirmTokenUnknown):
        c.redeem(second, "t", {})
    assert len(c._pending) == 1 and c._spent == {}


def test_outstanding_previews_are_bounded_and_the_oldest_goes_first(clock):
    c = Confirmations(clock)
    tokens = [c.issue("t", {}, "s") for _ in range(MAX_PENDING + 1)]
    assert len(c._pending) == MAX_PENDING
    with pytest.raises(ConfirmTokenUnknown):
        c.redeem(tokens[0], "t", {})
    assert c.redeem(tokens[-1], "t", {}) == "s"


def test_a_digest_refuses_what_it_cannot_represent():
    assert digest({"a": [1, None], "b": True}) == digest({"b": True, "a": (1, None)})
    for value in ({"a": object()}, {"a": float("nan")}):
        with pytest.raises((TypeError, ValueError)):
            digest(value)
