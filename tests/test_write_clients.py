"""``asusrouter_set_client_block`` (plan row H2) against the fake router that can be written to. No real router.

What a real router does with the change is not known: the four lists, the switches, and the service below are this
tool's model of them, ASSUMPTION AR-020."""

from __future__ import annotations

import pytest

from asusrouter_mcp.write_tools import clients

pytestmark = pytest.mark.anyio

TOOL = "asusrouter_set_client_block"
CLIENT = "AA:BB:CC:00:00:56"  # in the healthy fixtures' client list, nickname client-75
OTHER = "AA:BB:CC:00:00:48"
THIRD = "AA:BB:CC:00:00:99"  # has an entry, is not in the client list
NODE = "AA:BB:CC:00:00:02"
STRANGER = "AA:BB:CC:00:00:EE"
WINDOWS = "W03E21000700<W04122000800"  # the library's default schedule
CUSTOM = "M13E09001700"

MACS, NAMES, TYPES, TIMES = (
    "MULTIFILTER_MAC",
    "MULTIFILTER_DEVICENAME",
    "MULTIFILTER_ENABLE",
    "MULTIFILTER_MACFILTER_DAYTIME_V2",
)
LISTS = (MACS, NAMES, TYPES, TIMES)


def nvram(*entries: tuple[str, str, str, str], master: str = "1", block_all: str = "0") -> dict[str, str]:
    """The settings as ``nvram_get`` answers them: parallel lists, with ``<`` and ``>`` encoded."""
    columns = [">".join(column) for column in zip(*entries, strict=True)] if entries else ["", "", "", ""]
    out = {key: value.replace("<", "&#60").replace(">", "&#62") for key, value in zip(LISTS, columns, strict=True)}
    return {**out, "MULTIFILTER_ALL": master, "MULTIFILTER_BLOCK_ALL": block_all}


def sent(*entries: tuple[str, str, str, str], **extra: str) -> dict[str, str]:
    columns = [">".join(column) for column in zip(*entries, strict=True)]
    fields = dict(zip(LISTS, columns, strict=True))
    return {"action_mode": "apply", "rc_service": "restart_firewall", **extra, **fields}


SCHEDULED = (OTHER, "Sam tablet", "1", CUSTOM)
BLOCKED = (THIRD, "old phone", "2", WINDOWS)


async def test_blocking_adds_one_entry_and_keeps_the_others_byte_for_byte(write_rig):
    rig = await write_rig(nvram=nvram(SCHEDULED, BLOCKED))
    preview = await rig.call(TOOL, mac=CLIENT.lower().replace(":", "-"), blocked=True)
    assert preview["status"] == "preview" and rig.router.writes == []
    assert preview["current"] == {
        "client": CLIENT,
        "name": "client-75",
        "internet_access": "allowed",
        "blocked_clients": [THIRD],
        "parental_control": "on",
        "block_all": "off",
    }
    assert preview["changes"] == [{"setting": f"internet access of {CLIENT}", "before": "allowed", "after": "blocked"}]
    assert "restart" in preview["effect"]

    done = await rig.call(TOOL, mac=CLIENT, blocked=True, confirm_token=preview["confirm_token"])
    assert done["status"] == "applied" and done["current"]["internet_access"] == "blocked"
    assert done["current"]["blocked_clients"] == [THIRD, f"{CLIENT} (client-75)"]
    assert rig.router.writes == [sent(SCHEDULED, BLOCKED, (CLIENT, CLIENT, "2", WINDOWS))]


async def test_unblocking_switches_off_only_that_entry_and_keeps_its_name_and_schedule(write_rig):
    mine = (CLIENT.lower(), "kitchen screen", "2", CUSTOM)
    rig = await write_rig(nvram=nvram(SCHEDULED, mine, BLOCKED))
    done = await rig.confirm(TOOL, mac=CLIENT, blocked=False)
    assert done["status"] == "applied" and done["current"]["internet_access"] == "allowed"
    assert rig.router.writes == [sent(SCHEDULED, (CLIENT.lower(), "kitchen screen", "0", CUSTOM), BLOCKED)]


async def test_a_blocked_client_that_is_not_in_the_client_list_can_be_unblocked(write_rig):
    rig = await write_rig(nvram=nvram(BLOCKED))
    done = await rig.confirm(TOOL, mac=THIRD, blocked=False)
    assert done["status"] == "applied" and done["current"]["name"] is None


async def test_blocking_an_entry_that_is_switched_off_keeps_its_name_and_schedule(write_rig):
    rig = await write_rig(nvram=nvram((CLIENT, "", "0", CUSTOM)))
    done = await rig.confirm(TOOL, mac=CLIENT, blocked=True)
    assert done["status"] == "applied"
    assert rig.router.writes == [sent((CLIENT, "", "2", CUSTOM))]


@pytest.mark.parametrize(
    ("entries", "blocked"),
    [((), False), (((CLIENT, "x", "0", WINDOWS),), False), (((CLIENT, "x", "2", WINDOWS),), True)],
)
async def test_what_is_already_so_sends_nothing(write_rig, entries, blocked):
    rig = await write_rig(nvram=nvram(*entries))
    assert (await rig.call(TOOL, mac=CLIENT, blocked=blocked))["status"] == "no_change"
    assert rig.router.writes == []


async def test_with_parental_control_off_and_no_other_rule_blocking_turns_it_on_and_says_so(write_rig):
    off = (OTHER, "Sam tablet", "0", CUSTOM)
    rig = await write_rig(nvram=nvram(off, master="0"))
    preview = await rig.call(TOOL, mac=CLIENT, blocked=True)
    assert {"setting": "parental control", "before": "off", "after": "on"} in preview["changes"]
    assert "parental control" in preview["effect"].lower()
    done = await rig.call(TOOL, mac=CLIENT, blocked=True, confirm_token=preview["confirm_token"])
    assert done["status"] == "applied"
    assert rig.router.writes == [sent(off, (CLIENT, CLIENT, "2", WINDOWS), MULTIFILTER_ALL="1")]


async def test_with_parental_control_off_and_an_entry_already_blocking_only_the_switch_changes(write_rig):
    mine = (CLIENT, "x", "2", WINDOWS)
    rig = await write_rig(nvram=nvram(mine, master="0"))
    done = await rig.confirm(TOOL, mac=CLIENT, blocked=True)
    assert done["status"] == "applied"
    assert [c["setting"] for c in done["changes"]] == ["parental control", f"internet access of {CLIENT}"]


@pytest.mark.parametrize("other", [SCHEDULED, BLOCKED, (OTHER, "x", "7", WINDOWS)])
async def test_it_will_not_switch_on_rules_that_are_stored_for_other_clients(write_rig, other):
    rig = await write_rig(nvram=nvram(other, master="0"))
    error = await rig.error(TOOL, mac=CLIENT, blocked=True)
    assert error.startswith("write_refused: ") and "other clients" in error and "Nothing was changed." in error
    assert rig.router.writes == []


async def test_unblocking_never_touches_the_parental_control_switch(write_rig):
    rig = await write_rig(nvram=nvram((CLIENT, "x", "2", WINDOWS), SCHEDULED, master="0"))
    done = await rig.confirm(TOOL, mac=CLIENT, blocked=False)
    assert done["status"] == "applied" and done["current"]["parental_control"] == "off"
    assert "MULTIFILTER_ALL" not in rig.router.writes[0]


async def test_the_block_all_switch_is_shown_and_left_alone(write_rig):
    rig = await write_rig(nvram=nvram((CLIENT, "x", "2", WINDOWS), block_all="1"))
    preview = await rig.call(TOOL, mac=CLIENT, blocked=False)
    assert preview["current"]["block_all"] == "on" and "every device" in preview["effect"]
    assert "MULTIFILTER_BLOCK_ALL" not in preview["request"]


@pytest.mark.parametrize("blocked", [True, False])
@pytest.mark.parametrize("kind", ["1", "7", ""])
async def test_a_client_with_a_schedule_or_an_unknown_rule_is_left_alone(write_rig, kind, blocked):
    rig = await write_rig(nvram=nvram((CLIENT, "x", kind, CUSTOM)))
    error = await rig.error(TOOL, mac=CLIENT, blocked=blocked)
    assert error.startswith("write_refused: ") and "Nothing was changed." in error
    assert rig.router.writes == []


@pytest.mark.parametrize(
    ("settings", "why"),
    [
        ({**nvram(BLOCKED), "MULTIFILTER_ALL": ""}, "cannot be understood"),
        ({**nvram(BLOCKED), "MULTIFILTER_ENABLE": "2&#620"}, "cannot be understood"),
        ({**nvram(), "MULTIFILTER_DEVICENAME": "left over"}, "cannot be understood"),
        (nvram((CLIENT, "a", "0", WINDOWS), (CLIENT.lower(), "b", "2", WINDOWS)), "more than one"),
        (nvram((OTHER, "Sam&#39s tablet", "0", WINDOWS)), "cannot send back"),
    ],
)
async def test_a_list_it_cannot_read_or_keep_is_refused(write_rig, settings, why):
    rig = await write_rig(nvram=settings)
    error = await rig.error(TOOL, mac=CLIENT, blocked=True)
    assert error.startswith("write_refused: ") and why in error and "Sam" not in error
    assert rig.router.writes == []


async def test_a_setting_the_router_does_not_report_is_an_error(write_rig):
    settings = nvram(BLOCKED)
    del settings["MULTIFILTER_ALL"]
    rig = await write_rig(nvram=settings)
    await rig.error(TOOL, mac=CLIENT, blocked=True)
    assert rig.router.writes == []


async def test_a_full_list_takes_no_new_entry(write_rig):
    full = [(f"AA:BB:CC:00:01:{n:02X}", "x", "0", WINDOWS) for n in range(clients.MAX_ENTRIES)]
    rig = await write_rig(nvram=nvram(*full))
    assert "full" in await rig.error(TOOL, mac=CLIENT, blocked=True)


async def test_the_schedules_have_a_limit_too(write_rig):
    long = "<".join([CUSTOM] * clients.MAX_WINDOWS)
    rig = await write_rig(nvram=nvram((OTHER, "x", "0", long)))
    assert "full" in await rig.error(TOOL, mac=CLIENT, blocked=True)


@pytest.mark.parametrize(
    ("mac", "why"),
    [("kitchen", "not a MAC address"), (STRANGER, "not in the router's client list"), (NODE, "AiMesh")],
)
async def test_only_a_client_can_be_named(write_rig, mac, why):
    rig = await write_rig(nvram=nvram())
    error = await rig.error(TOOL, mac=mac, blocked=True)
    assert error.startswith("write_refused: ") and why in error
    assert rig.router.writes == []


async def test_a_change_to_the_list_since_the_preview_is_noticed(write_rig):
    rig = await write_rig(nvram=nvram(SCHEDULED))
    preview = await rig.call(TOOL, mac=CLIENT, blocked=True)
    rig.router.nvram.update(nvram(SCHEDULED, BLOCKED))
    again = await rig.call(TOOL, mac=CLIENT, blocked=True, confirm_token=preview["confirm_token"])
    assert again["status"] == "state_changed" and rig.router.writes == []


def test_a_name_the_deny_rule_matches_is_not_shown():
    assert clients._shown_name({"nickName": "my password"}, CLIENT) is None
    assert clients._shown_name({"nickName": "Alex laptop"}, CLIENT) == "Alex laptop"
    assert clients._shown_name({}, CLIENT) is None
    assert clients._shown_name(None, CLIENT) is None
