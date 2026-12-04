"""``asusrouter_get_firmware``: per node, the current version and whether an update is available, plus the router's
last check state (spec section 6). It never requests a check: that is a write, and v1 has no write path.
Group ``firmware``: ``detect_firmware.asp`` and the AiMesh node list from ``ajax_onboarding.asp``.

What the router says per node is its own ``fwver`` (current) and ``newfwver`` (the build it offers, empty when none).
``detect_firmware.asp`` has no per-node field, so it speaks only for the router, the first node in the list.

ASSUMPTION AR-007: a node's ``newfwver`` and ``detect_firmware.asp`` agree on whether an update is available, and an
empty ``newfwver`` on a node the router reports offline says nothing (the stuck node stops reporting one). So
``update_available`` is ``None`` for such a node, never ``False``. Nothing here guesses a version: ``latest`` is the
router's own string.
"""

from __future__ import annotations

from typing import Any, Literal

from mcp.server import MCPServer
from typing_extensions import TypedDict

from ..config import Config
from ..context import AppContext
from ..data import RouterData
from ..remote import tier
from ..tools import READ_ONLY
from .common import Envelope, envelope, run_read

CheckState = Literal["no_update", "update_available", "update_required", "checking"]

# The library's reading of webs_state_flag (asusrouter.modules.firmware.WebsFlag): 0 do not upgrade, 1 new firmware
# available, 2 upgrade forced. webs_state_update 0 means a check is running. ASSUMPTION AR-010: this reading.
_FLAG_STATE: dict[str, CheckState] = {"0": "no_update", "1": "update_available", "2": "update_required"}


class NodeFirmware(TypedDict):
    mac: str  # uppercase
    label: str | None  # the router's alias for the node
    model: str | None
    current: str | None  # the version the node is running, as the router reports it
    update_available: bool | None  # None when the router does not say (for example a node it reports offline)
    latest: str | None  # the router's own string for the newer build; None when there is none or it is unknown


class FirmwarePayload(Envelope):
    nodes: list[NodeFirmware]
    last_check_state: CheckState | None  # the router's own check, from detect_firmware.asp; None when unreadable


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _or_none(value: Any) -> str | None:
    return _text(value) or None


def check_state(firmware: dict[str, Any]) -> CheckState | None:
    """The router's last check, from ``webs_state_update`` and ``webs_state_flag``; ``None`` for anything else."""
    if _text(firmware.get("webs_state_update")) == "0":
        return "checking"
    return _FLAG_STATE.get(_text(firmware.get("webs_state_flag")))


def _node_row(
    record: dict[str, Any], *, is_router: bool, firmware: dict[str, Any], state: CheckState | None
) -> NodeFirmware:
    newer = _or_none(record.get("newfwver"))
    update_available: bool | None
    latest = newer
    if newer:
        update_available = True
    elif is_router and state in ("update_available", "update_required"):
        update_available = True  # its own check says so (ASSUMPTION AR-010), though its list entry does not
        latest = _or_none(firmware.get("webs_state_info"))
    elif (is_router and state == "no_update") or _text(record.get("online")) == "1":
        update_available = False  # the router says no update, or the node is online and reports none
    else:
        update_available = None  # offline or unreported: an empty newfwver says nothing (ASSUMPTION AR-007)
    return {
        "mac": _text(record.get("mac")).upper(),
        "label": _or_none(record.get("alias")),
        "model": _or_none(record.get("ui_model_name")) or _or_none(record.get("model_name")),
        "current": _or_none(record.get("fwver")),
        "update_available": update_available,
        "latest": latest,
    }


async def build_firmware(data: RouterData, config: Config) -> FirmwarePayload:
    groups, fresh = await data.fetch("firmware")
    firmware: dict[str, Any] = groups["firmware"]
    state = check_state(firmware)
    nodes = [
        _node_row(record, is_router=index == 0, firmware=firmware, state=state)
        for index, record in enumerate(groups["onboarding"]["nodes"])
    ]
    return {**envelope(config, fresh), "nodes": nodes, "last_check_state": state}


def register(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name="asusrouter_get_firmware", title="Get firmware status", annotations=READ_ONLY)
    @tier("read")
    async def asusrouter_get_firmware() -> FirmwarePayload:
        """Firmware version and update availability for the router and each AiMesh node.

        <use_case>
        Answer "is there a firmware update?" and "what version is each node on?".
        </use_case>

        <important_notes>
        - Read-only. It never asks the router to check for or install an update; it reports what the router
          already knows, cached for up to an hour.
        - `update_available` is null when the router does not say (for example for a node it reports offline);
          `latest` is the router's own version string, and null when there is no newer build.
        - `last_check_state` is the router's own check: no_update, update_available, update_required, or checking.
        </important_notes>
        """
        return await run_read(ctx, lambda data: build_firmware(data, ctx.config))
