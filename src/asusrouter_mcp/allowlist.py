"""The read allowlist: every request the client may build, and the deny rule for secrets.

Anything not listed here raises ``NotAllowed`` before a socket is touched. No entry here may become
a write: the endpoints below only read. What a write may send, and the keys it reads its state from, is a separate
list in ``writes.py``, built only when the owner enabled writes. The lists here are literals, not
derived from the ``asusrouter`` library's maps at import time, because the library is imported only by
``parse.py`` (a guardrail test enforces it). The WAN keys were taken from the library's WAN map as of
1.21.3 with the deny rule applied (none matched).
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from .errors import NotAllowed

READ_ENDPOINTS: frozenset[str] = frozenset(
    {
        "login.cgi",
        "Logout.asp",
        "ajax_onboarding.asp",
        "update_clients.asp",
        "get_port_status.cgi",
        "detect_firmware.asp",
        "ajax_status.xml",
        "appGet.cgi",
    }
)

# Hook functions allowed inside an appGet.cgi request. Uptime comes from devicemap's boot time, not a hook.
# get_clientlist is the client list for firmware whose update_clients.asp carries none (spec section 5.2).
READ_HOOKS: frozenset[str] = frozenset(
    {"nvram_get", "cpu_usage", "memory_usage", "netdev", "get_wan_unit", "get_clientlist"}
)

# Hook functions that take no argument, so one is refused.
_BARE_HOOKS: frozenset[str] = frozenset({"get_clientlist"})

# Never requested, and dropped from any parsed response before it reaches the cache (parse.py).
SECRET_KEY: re.Pattern[str] = re.compile(
    r"(?i)(psk|passwd|password|_key$|radius_key|secret|token|cookie|wpa_|serial_no|http_username)"
)

# A hook function name or argument is a bare identifier (nvram keys carry dots: wl0.1_ssid). Nothing that
# could close the call and open another, or add a query parameter.
_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9_.]*$")

_IDENTITY_KEYS = ("productid", "firmver", "buildno", "extendno", "label_mac", "lan_hwaddr", "odmpid")

# From the library's WAN map (get_wan_unit is a hook, not a key). `wan{0,1}_...` are the two WAN units.
_WAN_KEYS = (
    "link_internet",
    "link_wan",
    "link_wan1",
    "wans_mode",
    "wans_dualwan",
    "bond_wan",
    "wanports_bond",
    *(
        f"wan{unit}_{extra}{key}"
        for unit in (0, 1)
        for extra in ("", "x")
        for key in ("dns", "gateway", "ipaddr", "netmask", "proto", "lease", "expires")
    ),
    *(
        f"wan{unit}_{key}"
        for unit in (0, 1)
        for key in ("primary", "realip_ip", "realip_state", "state_t", "sbstate_t", "auxstate_t")
    ),
    # Shown only with ASUSROUTER_SHOW_WAN_ADDRESSES=true (the hostname is WAN identity, spec section 8).
    "ddns_enable_x",
    "ddns_hostname_x",
)

# Per radio (wl0..wl3) and per guest network on it (wl{n}.{m}, m = 1..3).
_RADIO_SUFFIXES = (
    "nband",
    "radio",
    "ssid",
    "channel",
    "chanspec",
    "bw",
    "closed",
    "auth_mode_x",
    "crypto",
    "bss_enabled",
    "lanaccess",
    "expire",
)
_RADIO_KEYS = (
    *(f"wl{n}_{s}" for n in range(4) for s in _RADIO_SUFFIXES),
    *(f"wl{n}.{m}_{s}" for n in range(4) for m in range(1, 4) for s in _RADIO_SUFFIXES),
    "wl_ifnames",
)

READ_NVRAM_KEYS: frozenset[str] = frozenset((*_IDENTITY_KEYS, *_WAN_KEYS, *_RADIO_KEYS))


def _refuse_hook(endpoint: str, why: str) -> NotAllowed:
    return NotAllowed(endpoint, message=f"Refused a request to {endpoint}: {why}. Nothing was sent.")


def check_request(endpoint: str, hook_calls: Sequence[tuple[str, str]] = ()) -> None:
    """Raise ``NotAllowed`` unless this request is on the read allowlist.

    ``endpoint`` must be in ``READ_ENDPOINTS``. Hook calls, ``(function, argument)`` pairs, are only
    allowed on ``appGet.cgi``; every function must be in ``READ_HOOKS``, every argument a bare
    identifier (and empty for ``get_clientlist``), and every ``nvram_get`` key in ``READ_NVRAM_KEYS``
    (which the deny rule keeps clear of secrets). One bad call refuses the whole request.
    """
    if endpoint not in READ_ENDPOINTS:
        raise NotAllowed(endpoint)
    if hook_calls and endpoint != "appGet.cgi":
        raise _refuse_hook(endpoint, "hook calls are only allowed on appGet.cgi")
    for function, argument in hook_calls:
        if function not in READ_HOOKS:
            raise _refuse_hook(endpoint, f"hook function {function[:40]!r} is not on the read allowlist")
        if argument and function in _BARE_HOOKS:
            raise _refuse_hook(endpoint, f"{function} takes no argument")
        if not _SAFE_TOKEN.fullmatch(argument):
            raise _refuse_hook(endpoint, f"an argument to {function} is not a plain identifier")
        if function == "nvram_get" and (argument not in READ_NVRAM_KEYS or SECRET_KEY.search(argument)):
            raise _refuse_hook(endpoint, f"nvram key {argument[:40]!r} is not on the read allowlist")


def build_hook(calls: Sequence[tuple[str, str]]) -> str:
    """The ``hook=`` query value for an appGet.cgi read, after ``check_request``: ``hook=fn(arg);fn(arg)``."""
    if not calls:
        raise _refuse_hook("appGet.cgi", "no hook calls to send")
    check_request("appGet.cgi", calls)
    return "hook=" + ";".join(f"{function}({argument})" for function, argument in calls)
