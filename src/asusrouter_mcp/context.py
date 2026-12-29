"""What every tool is handed at registration: the config, and the router data when the config allows one.

``make_context`` builds the ``RouterData`` (a ``RouterClient`` and a ``TtlCache``) only when every router setting
is present; nothing touches the network until a tool reads. A missing setting leaves ``data`` as ``None``, and
``require_data`` turns that into ``NotConfigured`` naming the variables, never their values.

``writes`` is the write path (``writes.py``), or ``None``. It exists only with ``ASUSROUTER_ENABLE_WRITES=true``:
without it that module is not even imported, and the client has no method that could change the router.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from . import write_tools
from .cache import TtlCache
from .client import RouterClient
from .config import Config
from .data import RouterData
from .errors import NotConfigured

if TYPE_CHECKING:
    from .writes import Writes


@dataclass
class AppContext:
    config: Config
    data: RouterData | None = None
    writes: Writes | None = None


def router_problems(config: Config) -> list[str]:
    """The missing or malformed ``ASUSROUTER_*`` variables (an ``MCP_HTTP_*`` problem does not stop reads)."""
    return [p for p in config.problems if p.startswith("ASUSROUTER_")]


def make_context(config: Config) -> AppContext:
    if router_problems(config) or not config.host:
        return AppContext(config, None)
    if config.enable_writes:
        from .writes import make_writes  # not loaded otherwise

        writes = make_writes(config, [action for module in write_tools.enabled(config) for action in module.ACTIONS])
        return AppContext(config, writes.data, writes)  # one client, one session, one cache for reads and writes
    return AppContext(config, RouterData(RouterClient(config), TtlCache()))


def require_data(ctx: AppContext) -> RouterData:
    """The router data, or ``NotConfigured`` naming what is missing."""
    if ctx.data is None:
        raise NotConfigured(router_problems(ctx.config) or ["ASUSROUTER_HOST"])
    return ctx.data
