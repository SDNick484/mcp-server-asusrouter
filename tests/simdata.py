"""Configs and a starter for ``RouterData`` backed by the fake router serving a fixture profile.

The read-tool tests (one per ``reads/<name>.py``) use these through the ``healthy``, ``stale``, and ``sim_router``
fixtures in ``conftest.py``::

    async def test_wan_addresses_hidden_by_default(healthy):
        assert "ip" not in await build_wan(healthy, CFG)

``CFG`` is what a ``build_<name>`` function reads its flags and system label from. Its host is a placeholder that
is never contacted: the ``RouterData`` passed alongside it already points at the fake router on 127.0.0.1.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from asusrouter_mcp.cache import TtlCache
from asusrouter_mcp.client import RouterClient
from asusrouter_mcp.config import Config
from asusrouter_mcp.data import RouterData
from asusrouter_mcp.sim.fake_router import FakeRouter

CFG = Config(
    host="192.0.2.1",
    username="admin",
    password="sim-password",
    tls_sha256="00" * 32,
    system_label="default",
)
CFG_SHOW = replace(CFG, show_wan_addresses=True)  # ASUSROUTER_SHOW_WAN_ADDRESSES=true
CFG_INSECURE = replace(CFG, tls_sha256=None, allow_insecure_http=True)  # ASUSROUTER_ALLOW_INSECURE_HTTP=true


@dataclass
class SimRouter:
    """A running fake router and the ``RouterData`` reading from it (on the test's fake clock)."""

    router: FakeRouter
    data: RouterData
    clock: Any

    async def close(self) -> None:
        await self.data.close()
        await self.router.stop()


async def start_sim_router(
    profile: str, clock: Any, *, sources: Mapping[str, str] | None = None, **knobs: Any
) -> SimRouter:
    """Serve ``profile`` (``healthy`` or ``stale_node``), with ``sources`` replacing single fixture bodies by source
    name (``{"hook_wlan": crafted_text}``), and return ``RouterData`` reading from it."""
    router = FakeRouter.with_profile(profile, sources=sources, **knobs)
    port = await router.start()
    config = replace(
        CFG, host="127.0.0.1", username=router.username, password=router.password, port=port, tls_sha256=None
    )
    client = RouterClient(replace(config, allow_insecure_http=True), clock=clock, sleep=clock.sleep)
    return SimRouter(router, RouterData(client, TtlCache(clock=clock)), clock)
