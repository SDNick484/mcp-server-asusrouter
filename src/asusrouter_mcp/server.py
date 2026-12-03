"""The MCP server. In this scaffold it has one placeholder tool; the six real tools arrive with the data layer.

How a decorated function becomes a tool the model can call:
  - ``@mcp.tool()`` registers it; it then appears in the client's ``tools/list``.
  - ``@tier(...)``, directly under it, says what the tool can do, so an automated caller can be refused
    what it may not do. Every tool here is ``read``: v1 has no write path.
  - The docstring becomes the tool's description, the signature its input schema, and the return type
    (a TypedDict) its output schema.
"""

from __future__ import annotations

from typing import Literal, NotRequired

from mcp.server import MCPServer
from typing_extensions import TypedDict

from . import __version__
from .config import Config
from .remote import tier
from .tools import READ_ONLY, trim_tools

INSTRUCTIONS = (
    "Read-only view of a stock ASUSWRT router and its AiMesh nodes: who is on the network and where they "
    "are attached, whether the mesh is healthy, what the WAN is doing, how the radios are set, and whether "
    "firmware is current. Call asusrouter_get_status first. Nothing here changes the router."
)


class StatusReport(TypedDict):
    status: Literal["not_configured", "not_implemented"]
    problems: list[str]  # names of the missing or malformed ASUSROUTER_* variables, never their values
    hint: NotRequired[str]


def build_server(config: Config) -> MCPServer:
    """An MCPServer for ``config``. Missing configuration does not stop it: tools answer ``not_configured``."""
    mcp = MCPServer("asusrouter", version=__version__, instructions=INSTRUCTIONS)

    @mcp.tool(title="Get router status", annotations=READ_ONLY)
    @tier("read")
    def asusrouter_get_status() -> StatusReport:
        """Router status. Call this first.

        <use_case>
        Check the server is configured and, once the data layer lands, get the router model, firmware,
        mesh health, WAN state, client counts, and warnings in one call.
        </use_case>

        <important_notes>
        - Read-only.
        - When variables are missing, `status` is `not_configured` and `problems` names them.
        </important_notes>
        """
        if config.problems:
            return {
                "status": "not_configured",
                "problems": list(config.problems),
                "hint": "Set these environment variables: " + ", ".join(config.problems),
            }
        return {"status": "not_implemented", "problems": []}

    # Every tool is registered by now: shorten what tools/list sends (see tools.py).
    trim_tools(mcp)
    return mcp
