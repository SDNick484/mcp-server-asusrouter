"""``asusrouter_set_leds``: the router's LEDs on or off (spec section 11, plan row H4).

The state is read from two places, because the router has two. One is the setting this tool saves. The other is the
router's own entry in the AiMesh node list: switching the LEDs on the web UI's AiMesh page changes that entry only, and
leaves the setting as it was (asusrouter 2.0.3, ``modules/led/source.py``). The LEDs are said to be already as asked,
or changed as asked, only when everything the router reports says so.

Whether a change reaches the AiMesh nodes' LEDs is not known, and nothing here says either way.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from mcp.server import MCPServer

from ..context import AppContext
from ..errors import WriteRefused
from ..remote import tier
from ..tools import ACT_IDEMPOTENT
from ..writes import Change, ConfirmToken, FreshReader, Plan, WriteAction, WritePayload, run_write

TOOL = "asusrouter_set_leds"

# ASSUMPTION AR-024: the setting, its two values, and the service that puts them into effect.
SET = WriteAction(name="leds.set", service="start_ctrl_led", params={"led_val": r"[01]"}, reads=("led_val",))
ACTIONS = (SET,)

_STATES = {"0": "off", "1": "on"}
_NOT_REPORTED = "not reported"
_EFFECT = (
    "Saves the router's LED setting as {state} and restarts its LED control. No network setting is sent. Whether this "
    "also switches the LEDs of the AiMesh nodes, or only the router's own, is not known."
)


def _state(value: Any) -> str:
    """``on`` or ``off``, or a refusal: a value that is not understood is not guessed at."""
    text = str(value).strip()
    if not text:
        # ASSUMPTION AR-024: blank is passing (2.0.3, modules/led/action.py), so the read-back waits past it.
        raise WriteRefused(
            "The router's LED setting reads blank, as it can for a moment after a change. Try again in a few seconds. "
            "Nothing was changed."
        )
    if text not in _STATES:
        raise WriteRefused("The router reports an LED setting this tool does not understand. Nothing was changed.")
    return _STATES[text]


def _mesh_state(onboarding: Mapping[str, Any], identity: Mapping[str, Any]) -> str:
    """What the router's own AiMesh entry says, found by its LAN MAC and never by its place in the list."""
    own = {str(identity.get(key) or "").upper() for key in ("lan_hwaddr", "label_mac")} - {""}
    for node in onboarding["nodes"]:
        if str(node.get("mac") or "").upper() not in own:
            continue
        config = node.get("config")
        control = config.get("ctrl_led") if isinstance(config, Mapping) else None
        if isinstance(control, Mapping) and "led_val" in control:
            return _state(control["led_val"])  # ASSUMPTION AR-024: where the AiMesh page keeps it
        break
    return _NOT_REPORTED


async def plan_leds(fresh: FreshReader, on: bool) -> Plan:
    setting = _state((await fresh.nvram("led_val"))["led_val"])
    mesh = _mesh_state(await fresh.source("onboarding"), await fresh.source("hook_identity"))
    leds = setting if mesh in (setting, _NOT_REPORTED) else "mixed"
    current = {"leds": leds, "router_setting": setting, "aimesh_setting": mesh}
    wanted = "on" if on else "off"
    if leds == wanted:
        return Plan(current)
    return Plan(
        current,
        SET,
        {"led_val": "1" if on else "0"},
        [Change("leds", leds, wanted)],
        _EFFECT.format(state=wanted),
    )


def register(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name=TOOL, title="Turn the router's LEDs on or off", annotations=ACT_IDEMPOTENT)
    @tier("everyday")
    async def asusrouter_set_leds(on: bool, confirm_token: ConfirmToken = None) -> WritePayload:
        """Turn the router's LEDs on or off. Whether the AiMesh nodes' LEDs follow is not known. Call without
        confirm_token for a preview, show it to the user, and confirm only if they agree."""
        return await run_write(
            ctx, tool=TOOL, args={"on": on}, plan=lambda fresh: plan_leds(fresh, on), confirm_token=confirm_token
        )
