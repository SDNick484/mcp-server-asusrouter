"""What every read tool shares: the payload envelope, the error mapping, and ``run_read``, which joins them.

A read module has a pure-ish ``build_<name>(data, config, **args)`` that calls ``data.fetch(group)`` and returns its
TypedDict payload (a subclass of ``Envelope``), and a ``register(mcp, ctx)`` whose tool is a thin wrapper::

    @mcp.tool(name="asusrouter_get_wan", title="Get WAN state", annotations=READ_ONLY)
    @tier("read")
    async def asusrouter_get_wan() -> WanPayload:
        \"\"\"...\"\"\"
        return await run_read(ctx, lambda data: build_wan(data, ctx.config))

and builds the envelope from what ``fetch`` returned::

    groups, fresh = await data.fetch("wan")
    return {**envelope(config, fresh), "link_up": ...}

With several groups, ``cache.combine([fresh_a, fresh_b])`` gives the one ``Freshness`` for the envelope.
"""

from __future__ import annotations

import datetime
from collections.abc import Awaitable, Callable
from typing import NotRequired, TypeVar

from mcp.server.mcpserver.exceptions import ToolError
from typing_extensions import TypedDict

from ..cache import Freshness
from ..config import Config
from ..context import AppContext, require_data
from ..data import RouterData
from ..errors import RouterError

T = TypeVar("T")


class Envelope(TypedDict):
    """Carried by every payload (spec section 6): the system label, when the answer was made, and whether it is
    stale; when it is, how old the data is and why it could not be refreshed (an error code)."""

    system: str
    generated_at: str  # ISO 8601, UTC, seconds: 2026-12-03T12:00:05Z
    stale: bool
    age_seconds: NotRequired[float]
    stale_reason: NotRequired[str]


def envelope(config: Config, fresh: Freshness, *, now: datetime.datetime | None = None) -> Envelope:
    moment = (now or datetime.datetime.now(datetime.UTC)).astimezone(datetime.UTC)
    out: Envelope = {
        "system": config.system_label,
        "generated_at": moment.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "stale": fresh.stale,
    }
    if fresh.stale:
        out["age_seconds"] = round(fresh.age_seconds, 1)
        if fresh.stale_reason:
            out["stale_reason"] = fresh.stale_reason
    return out


def tool_error(err: RouterError) -> ToolError:
    """The MCP tool error for ``err``: one line, ``<code>: <message>``.

    The SDK turns a raised ``ToolError`` into an ``isError`` result with this text as its only content (it has no
    way to attach structured content to an error), so the stable code leads the message, where a model or a
    polling client can read it.
    """
    return ToolError(f"{err.code}: {' '.join(str(err).split())}")


async def run_read(ctx: AppContext, build: Callable[[RouterData], Awaitable[T]]) -> T:
    """``build`` with the router data; ``NotConfigured`` and every other ``RouterError`` become ``tool_error``."""
    try:
        return await build(require_data(ctx))
    except RouterError as err:
        raise tool_error(err) from None
