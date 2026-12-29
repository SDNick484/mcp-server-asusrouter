"""The MCP server: six read-only tools, one per module under ``reads/``, registered in a fixed order, then the write
tools the owner enabled, one per module under ``write_tools/`` (none by default).

How a decorated function becomes a tool the model can call:
  - ``@mcp.tool(...)`` registers it; it then appears in the client's ``tools/list``.
  - ``@tier(...)``, directly under it, says what the tool can do, so an automated caller can be refused
    what it may not do. The read tools are ``read``; a write tool never is.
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

from . import __version__, reads, remote, write_tools
from .config import Config
from .context import AppContext, make_context
from .tools import trim_tools

_VIEW = (
    "view of a stock ASUSWRT router and its AiMesh nodes: who is on the network and where they "
    "are attached, whether the mesh is healthy, what the WAN is doing, how the radios are set, and whether "
    "firmware is current. Call asusrouter_get_status first."
)
INSTRUCTIONS = f"Read-only {_VIEW} Nothing here changes the router."
# When at least one write tool is registered.
WRITE_INSTRUCTIONS = (
    f"A {_VIEW} The tools that take a confirm_token change the router. Called without it they only preview: show the "
    "person the preview, and call again with the token only once they agree. Never repeat a change whose answer is "
    "unconfirmed without a new preview."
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

    writers = write_tools.enabled(config)  # empty unless ASUSROUTER_ENABLE_WRITES is on
    instructions = WRITE_INSTRUCTIONS if writers else INSTRUCTIONS
    mcp = MCPServer(
        "asusrouter",
        version=__version__,
        instructions=instructions,
        lifespan=lifespan,
        # How a person's yes to a costly call is sealed: bound to the caller who was asked, one yes for one run.
        request_state_security=remote.request_state_security(),
    )
    for module in reads.MODULES:
        module.register(mcp, ctx)
    for writer in writers:
        writer.register(mcp, ctx)
    # Every tool is registered by now: shorten what tools/list sends (see tools.py).
    trim_tools(mcp)
    return mcp
