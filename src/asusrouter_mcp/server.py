"""The MCP server: six read-only tools, one per module under ``reads/``, registered in a fixed order.

How a decorated function becomes a tool the model can call:
  - ``@mcp.tool(...)`` registers it; it then appears in the client's ``tools/list``.
  - ``@tier(...)``, directly under it, says what the tool can do, so an automated caller can be refused
    what it may not do. Every tool here is ``read``: v1 has no write path.
  - The docstring becomes the tool's description, the signature its input schema, and the return type
    (a TypedDict) its output schema.

Every module gets the same ``AppContext`` (``context.py``): the config, and the cached router data when the config
is complete. The server's lifespan logs out of the router on shutdown.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Final

from mcp.server import MCPServer

from . import __version__, reads
from .config import Config
from .context import AppContext, make_context
from .tools import trim_tools

INSTRUCTIONS = (
    "Read-only view of a stock ASUSWRT router and its AiMesh nodes: who is on the network and where they "
    "are attached, whether the mesh is healthy, what the WAN is doing, how the radios are set, and whether "
    "firmware is current. Call asusrouter_get_status first. Nothing here changes the router."
)

# The order tools/list gives them in: reads.MODULES registers them in this order.
TOOL_ORDER: Final = (
    "asusrouter_get_status",
    "asusrouter_list_clients",
    "asusrouter_get_topology",
    "asusrouter_get_wan",
    "asusrouter_get_wifi",
    "asusrouter_get_firmware",
)


def build_server(config: Config, *, context: AppContext | None = None) -> MCPServer:
    """An MCPServer for ``config``. Missing configuration does not stop it: tools answer ``not_configured``.

    ``context`` replaces the one built from ``config`` (tests pass one whose data reads from the fake router).
    """
    ctx = context if context is not None else make_context(config)

    @asynccontextmanager
    async def lifespan(_server: MCPServer) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if ctx.data is not None:
                await ctx.data.close()  # Logout.asp when logged in, then close the session

    mcp = MCPServer("asusrouter", version=__version__, instructions=INSTRUCTIONS, lifespan=lifespan)
    for module in reads.MODULES:
        module.register(mcp, ctx)
    # Every tool is registered by now: shorten what tools/list sends (see tools.py).
    trim_tools(mcp)
    return mcp
