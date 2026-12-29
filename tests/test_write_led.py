"""``asusrouter_set_leds`` against the fake router that can be written to. How a real router answers is captured
nowhere: the fake here is the model ASSUMPTION AR-024 records."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.anyio

TOOL = "asusrouter_set_leds"
ONBOARDING = "ajax_onboarding.asp"
CTRL = '"ctrl_led":{{"led_val":"{}"}}'
# What the fixture carries for the router (first) and the node: both on.
ON_IN_MESH = CTRL.format("1")


def set_mesh(rig, router: str | None = None, node: str | None = None) -> None:
    """Rewrite the ``ctrl_led`` section of the router's (first) and the node's (second) AiMesh entry."""
    text = rig.router.responses[ONBOARDING]
    parts = text.split('"ctrl_led":{')
    assert len(parts) == 3
    for index, value in ((1, router), (2, node)):
        if value is not None:
            parts[index] = f'"led_val":"{value}"}}' + parts[index].split("}", 1)[1]
    rig.router.responses[ONBOARDING] = '"ctrl_led":{'.join(parts)


async def start(write_rig, value: str = "1", mesh: str | None = None, *, follows: bool = True):
    """A rig whose router setting is ``value`` and whose AiMesh entry says ``mesh`` (by default the same). With
    ``follows``, a write also moves the entry, as the library expects (ASSUMPTION AR-024)."""
    rig = await write_rig(nvram={"led_val": value})
    set_mesh(rig, router=value if mesh is None else mesh)
    if follows:
        rig.router.on_write = lambda fields: set_mesh(rig, router=fields["led_val"])
    return rig


@pytest.mark.parametrize(("on", "was", "value"), [(False, "1", "0"), (True, "0", "1")])
async def test_preview_then_confirm_switches_the_leds(write_rig, on, was, value):
    rig = await start(write_rig, was)
    before, after = ("off", "on") if on else ("on", "off")
    preview = await rig.call(TOOL, on=on)
    assert preview["status"] == "preview" and rig.router.writes == []
    assert preview["current"] == {"leds": before, "router_setting": before, "aimesh_setting": before}
    assert preview["changes"] == [{"setting": "leds", "before": before, "after": after}]
    assert preview["request"] == {"service": "start_ctrl_led", "led_val": value}
    done = await rig.call(TOOL, on=on, confirm_token=preview["confirm_token"])
    assert done["status"] == "applied"
    assert done["current"] == {"leds": after, "router_setting": after, "aimesh_setting": after}
    assert rig.router.writes == [{"action_mode": "apply", "rc_service": "start_ctrl_led", "led_val": value}]


@pytest.mark.parametrize("on", [True, False])
async def test_the_effect_says_what_is_not_known_about_the_nodes(write_rig, on):
    rig = await start(write_rig, "0" if on else "1")
    effect = (await rig.call(TOOL, on=on))["effect"]
    assert "AiMesh nodes" in effect and "not known" in effect


@pytest.mark.parametrize(("value", "on"), [("1", True), ("0", False)])
async def test_already_so_sends_nothing(write_rig, value, on):
    rig = await start(write_rig, value)
    answer = await rig.call(TOOL, on=on)
    assert answer["status"] == "no_change" and "confirm_token" not in answer
    assert rig.router.writes == []


async def test_a_router_without_an_aimesh_led_entry_is_read_from_its_setting(write_rig):
    rig = await start(write_rig, "1", follows=False)
    rig.router.responses[ONBOARDING] = rig.router.responses[ONBOARDING].replace(ON_IN_MESH + ",", "", 1)
    done = await rig.confirm(TOOL, on=False)
    assert done["status"] == "applied"
    assert done["current"] == {"leds": "off", "router_setting": "off", "aimesh_setting": "not reported"}


async def test_the_nodes_entry_is_not_taken_for_the_routers(write_rig):
    rig = await start(write_rig, "1")
    set_mesh(rig, node="0")
    assert (await rig.call(TOOL, on=True))["status"] == "no_change"


@pytest.mark.parametrize(("value", "mesh"), [("0", "1"), ("1", "0")])
@pytest.mark.parametrize("on", [True, False])
async def test_two_readings_that_disagree_are_never_already_so(write_rig, value, mesh, on):
    # 2.0.3: the AiMesh page switches the LED in the mesh config only, so the setting alone can be out of date.
    rig = await start(write_rig, value, mesh)
    preview = await rig.call(TOOL, on=on)
    assert preview["status"] == "preview" and preview["current"]["leds"] == "mixed"


async def test_an_aimesh_entry_that_does_not_follow_is_not_reported_as_applied(write_rig):
    rig = await start(write_rig, "1", follows=False)
    done = await rig.confirm(TOOL, on=False)
    assert done["status"] == "not_applied"
    assert done["current"] == {"leds": "mixed", "router_setting": "off", "aimesh_setting": "on"}


async def test_the_token_covers_the_aimesh_setting(write_rig):
    rig = await start(write_rig, "1")
    token = (await rig.call(TOOL, on=False))["confirm_token"]
    set_mesh(rig, router="0")
    assert (await rig.call(TOOL, on=False, confirm_token=token))["status"] == "state_changed"
    assert rig.router.writes == []


@pytest.mark.parametrize(
    ("value", "mesh", "why"),
    [
        ("", "1", "blank"),
        ("1", "", "blank"),
        ("2", "1", "does not understand"),
        ("1", "yes", "does not understand"),
        ("on", "1", "does not understand"),
    ],
)
async def test_a_value_it_does_not_understand_is_refused(write_rig, value, mesh, why):
    rig = await start(write_rig, value, mesh)
    for on in (True, False):
        error = await rig.error(TOOL, on=on)
        assert error.startswith("write_refused: ") and why in error and "Nothing was changed." in error
    assert rig.router.writes == []


async def test_a_blank_reading_after_the_change_is_waited_out(write_rig):
    # 2.0.3 led/action.py: led_val reads blank for a moment while the LED service restarts.
    rig = await start(write_rig, "1")
    sleep = rig.clock.sleep

    async def settling(seconds):
        await sleep(seconds)
        rig.router.nvram["led_val"] = "" if len(rig.clock.slept) < 2 else "0"

    rig.ctx.writes._sleep = settling
    done = await rig.confirm(TOOL, on=False)
    assert done["status"] == "applied" and done["current"]["leds"] == "off" and rig.clock.slept == [1.0, 3.0]
    assert len(rig.router.writes) == 1


async def test_a_reading_that_stays_blank_is_unconfirmed(write_rig):
    rig = await start(write_rig, "1")

    def blank(fields: dict[str, str]) -> None:
        rig.router.saves = False
        rig.router.nvram["led_val"] = ""

    rig.router.on_write = blank
    done = await rig.confirm(TOOL, on=False)
    assert done["status"] == "unconfirmed" and len(rig.router.writes) == 1
    assert rig.clock.slept == [1.0, 3.0, 6.0]
