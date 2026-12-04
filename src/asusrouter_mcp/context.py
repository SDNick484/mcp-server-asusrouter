"""What every read tool is handed at registration: the config, and the router data when the config allows one.

``make_context`` builds the ``RouterData`` (a ``RouterClient`` and a ``TtlCache``) only when every router setting
is present; nothing touches the network until a tool reads. A missing setting leaves ``data`` as ``None``, and
``require_data`` turns that into ``NotConfigured`` naming the variables, never their values.
"""

from __future__ import annotations

from dataclasses import dataclass

from .cache import TtlCache
from .client import RouterClient
from .config import Config
from .data import RouterData
from .errors import NotConfigured


@dataclass
class AppContext:
    config: Config
    data: RouterData | None = None


def router_problems(config: Config) -> list[str]:
    """The missing or malformed ``ASUSROUTER_*`` variables (an ``MCP_HTTP_*`` problem does not stop reads)."""
    return [p for p in config.problems if p.startswith("ASUSROUTER_")]


def make_context(config: Config) -> AppContext:
    if router_problems(config) or not config.host:
        return AppContext(config, None)
    return AppContext(config, RouterData(RouterClient(config), TtlCache()))


def require_data(ctx: AppContext) -> RouterData:
    """The router data, or ``NotConfigured`` naming what is missing."""
    if ctx.data is None:
        raise NotConfigured(router_problems(ctx.config) or ["ASUSROUTER_HOST"])
    return ctx.data
