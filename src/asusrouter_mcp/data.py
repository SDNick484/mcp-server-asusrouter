"""What the read tools ask for: named sources, grouped as the spec's cache table (section 5.4), read through the
client and the parsers, and cached.

A *source* is one request to the router and the parser for its answer (``SOURCES``). A *group* is what one tool
needs (``GROUP_SOURCES``), with the TTL from the spec (``TTL``). ``RouterData.fetch(group)`` returns
``{source name: parsed answer}`` for the group's sources and one ``Freshness`` for them all.

The cache is keyed by source, not by group, and each group reads with its own TTL: ``onboarding`` feeds five groups
but is fetched once, and reused by any group that still finds it fresh enough (a 45 s old copy serves
``topology``, 60 s, but not ``clients``, 30 s). Sources are read one after another, not all at once: a group has at
most four, each answers in tens of milliseconds, and a small router is better asked one thing at a time.

One source has a stand-in (``FALLBACK_SOURCES``): on firmware whose ``update_clients.asp`` carries no client data, the
records are read from the ``get_clientlist`` hook and served as ``update_clients``, so the read tools do not know the
difference. The page is what decides: the hook is asked only once the page has answered with its stub, and from then
on, for the life of the process, only the hook is. A page that carries data never costs a second request.

What ``fetch`` returns is a deep copy, so a read module that reshapes its input in place cannot change the cache.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable, Mapping
from functools import partial
from types import MappingProxyType
from typing import Any, Final, Literal, NamedTuple

from .allowlist import READ_NVRAM_KEYS
from .cache import Freshness, TtlCache, combine
from .client import HOOK, RouterClient
from .parse import (
    ClientListStub,
    parse_clientlist_hook,
    parse_devicemap,
    parse_firmware,
    parse_hook,
    parse_onboarding,
    parse_port_status,
    parse_update_clients,
)

log = logging.getLogger(__name__)

Group = Literal["clients", "status", "wan", "topology", "wifi", "firmware"]

TTL: Final[Mapping[Group, float]] = MappingProxyType(
    {"clients": 30.0, "status": 30.0, "wan": 30.0, "topology": 60.0, "wifi": 300.0, "firmware": 3600.0}
)


class Source(NamedTuple):
    """One read: the endpoint, its query parameters (a mapping) or, for ``appGet.cgi``, its hook calls (a tuple of
    ``(function, argument)`` pairs), and the parser for the answer."""

    endpoint: str
    request: Mapping[str, str] | tuple[tuple[str, str], ...]
    parser: Callable[[str], Any]


def _nvram(keys: frozenset[str]) -> tuple[tuple[str, str], ...]:
    return tuple(("nvram_get", key) for key in sorted(keys))  # sorted: the same request every time


# The allowlisted nvram keys, split by what they describe. A test checks the three parts cover READ_NVRAM_KEYS
# exactly, so a key added to the allowlist without a place here fails.
_IDENTITY_KEYS = frozenset({"productid", "firmver", "buildno", "extendno", "label_mac", "lan_hwaddr", "odmpid"})
_RADIO_KEYS = frozenset(k for k in READ_NVRAM_KEYS if k.startswith("wl"))
_WAN_KEYS = frozenset(
    k for k in READ_NVRAM_KEYS if k.startswith(("wan", "link_", "bond_wan", "ddns_")) and k not in _RADIO_KEYS
)

SOURCES: Final[Mapping[str, Source]] = MappingProxyType(
    {
        "onboarding": Source("ajax_onboarding.asp", MappingProxyType({}), parse_onboarding),
        "update_clients": Source("update_clients.asp", MappingProxyType({}), parse_update_clients),
        "hook_clients": Source(HOOK, (("get_clientlist", ""),), parse_clientlist_hook),
        "port_status": Source("get_port_status.cgi", MappingProxyType({"node_mac": "all"}), parse_port_status),
        "firmware": Source("detect_firmware.asp", MappingProxyType({}), parse_firmware),
        "devicemap": Source("ajax_status.xml", MappingProxyType({}), parse_devicemap),
        # The library's arguments for these hooks (asusrouter 2.0.2, modules.system_status.legacy and
        # modules.traffic.interface.source).
        "hook_main": Source(
            HOOK, (("cpu_usage", "appobj"), ("memory_usage", "appobj"), ("netdev", "appobj")), parse_hook
        ),
        "hook_identity": Source(HOOK, _nvram(_IDENTITY_KEYS), parse_hook),
        "hook_wan": Source(HOOK, (("get_wan_unit", ""), *_nvram(_WAN_KEYS)), parse_hook),
        "hook_wlan": Source(HOOK, _nvram(_RADIO_KEYS), parse_hook),
    }
)

# Spec section 5.4, plus two sources the groups need beyond it. hook_identity for topology: the router's own LAN MAC is
# what tells the router from the AiMesh nodes in the onboarding list (in the stale capture both report level 0 and
# re_path 0). hook_wan for status: the WAN unit's own state backs wan_up (ASSUMPTION AR-017). It is the source the wan
# group reads, cached by name, so a fresh answer costs no extra request.
GROUP_SOURCES: Final[Mapping[Group, tuple[str, ...]]] = MappingProxyType(
    {
        "clients": ("onboarding", "update_clients"),
        "status": ("hook_main", "hook_identity", "hook_wan", "devicemap", "onboarding"),
        "wan": ("hook_wan", "devicemap"),
        "topology": ("onboarding", "port_status", "hook_identity"),
        "wifi": ("hook_wlan", "onboarding"),
        "firmware": ("firmware", "onboarding"),
    }
)


# A source read in place of another once that one has said its data is not there (ASSUMPTION AR-016).
FALLBACK_SOURCES: Final[Mapping[str, str]] = MappingProxyType({"update_clients": "hook_clients"})


class RouterData:
    """Cached, parsed router data by group. The one object the read tools get their data from."""

    def __init__(self, client: RouterClient, cache: TtlCache) -> None:
        self._client = client
        self._cache = cache
        self._stubs: set[str] = set()  # sources whose endpoint answered with its stub: read their fallback instead

    @property
    def client(self) -> RouterClient:
        return self._client

    async def fetch(self, group: Group) -> tuple[dict[str, Any], Freshness]:
        """``{source name: parsed answer}`` for ``group``, and how fresh it is.

        Raises the source's ``RouterError`` when a source cannot be read and was never read before; otherwise a
        failed read serves the last answer, marked stale.
        """
        ttl = TTL[group]
        out: dict[str, Any] = {}
        parts: list[Freshness] = []
        for name in GROUP_SOURCES[group]:
            value, fresh = await self._cache.get(name, ttl, partial(self._read, name))
            out[name] = copy.deepcopy(value)
            parts.append(fresh)
        return out, combine(parts)

    async def read_fresh(self, name: str) -> Any:
        """One source straight from the router, past the cache (a write's preview, re-read, and read-back)."""
        return await self._read(name)

    def expire(self) -> None:
        """The router was just changed: every cached answer is out of date (it can still be served as stale)."""
        self._cache.expire()

    async def _read(self, name: str) -> Any:
        """The parsed answer for a source, from its fallback when its own endpoint is known to carry no data."""
        if name not in self._stubs:
            try:
                return await self._request(name)
            except ClientListStub:
                self._stubs.add(name)
                log.info("%s carries no client data; reading %s from now on", SOURCES[name].endpoint, HOOK)
        return await self._request(FALLBACK_SOURCES[name])

    async def _request(self, name: str) -> Any:
        source = SOURCES[name]
        if isinstance(source.request, tuple):
            text = await self._client.read_hook(source.request)
        else:
            text = await self._client.read(source.endpoint, source.request or None)
        return source.parser(text)

    async def close(self) -> None:
        """Log out and close the client's session (the server's lifespan calls this on shutdown)."""
        await self._client.close()
