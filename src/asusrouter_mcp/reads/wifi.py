"""``asusrouter_get_wifi``: radios (band from ``nband``) and guest networks, never a key or password.
Group ``wifi``: the radio nvram keys (``hook_wlan``) and onboarding (client counts, the fronthaul SSID).

What the router reports, and what is derived from it:

- A radio is ``wl{n}`` for n in 0..3. It is listed only when the router gives it a ``nband``: an empty one (the
  fourth radio on a three-radio router) means there is no such radio, and its guest slots are left out too. The
  band comes from ``nband`` alone (ASSUMPTION AR-003), never from the radio's index or interface name.
- ``interface`` is the n-th name in ``wl_ifnames`` (unit order, ASSUMPTION AR-013); ``None`` when the list is
  shorter.
- ``enabled``, ``hidden``, ``channel``, ``width``, ``security``, and ``ssid`` are the router's own settings for the
  radio's base network, passed through. ``channel`` is the configured channel (``None`` when set to auto, ``0``).
  ``width`` is the router's ``wl{n}_bw`` code, not translated to MHz (ASSUMPTION AR-014). ``security`` is
  ``wl{n}_auth_mode_x`` (``psk2sae``, ``sae``, ``open``, ``owe``, ...), never a key.
- On an AiMesh router the base network ``wl{n}`` is the hidden backhaul network, and the SSID clients see is the
  router node's ``ap*_ssid_fh`` in onboarding (ASSUMPTION AR-013). It is reported as ``fronthaul_ssid`` (``None``
  when onboarding does not name one), a field beyond the spec's list. That is also why slot 1 on such a router is
  not a guest network: a ``wl{n}.{m}`` slot whose SSID is its band's fronthaul SSID is the main network and is left
  out of ``guest_networks``. With no fronthaul SSID from the router, nothing says so, and every slot is listed.
- A guest row's ``expires`` is the slot's ``expire`` in seconds (``None`` for 0) and ``lan_access`` its
  ``lanaccess`` (ASSUMPTION AR-014).
- ``clients`` counts the clients attached to the router node (the first node) over the radio's band, guest
  networks included (ASSUMPTION AR-014). The router counts per band, not per radio, so a band with two radios gives
  ``None`` for both.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from mcp.server import MCPServer
from typing_extensions import TypedDict

from ..config import Config
from ..context import AppContext
from ..data import RouterData
from ..derive import Band, band_from_connection_key, band_from_nband
from ..remote import tier
from ..tools import READ_ONLY
from .common import Envelope, envelope, run_read

_RADIO_UNITS = range(4)  # wl0..wl3: the radio keys the allowlist reads
_GUEST_SLOTS = range(1, 4)  # wl{n}.1 .. wl{n}.3
_FRONTHAUL_FIELD: Mapping[Band, str] = {"2.4GHz": "ap2g_ssid_fh", "5GHz": "ap5g_ssid_fh", "6GHz": "ap6g_ssid_fh"}


class RadioRow(TypedDict):
    interface: str | None  # ra0, rai0, rax0, ...
    band: Band | None  # from nband; None only for a band value we do not know
    enabled: bool | None
    ssid: str | None  # the radio's base network (the hidden backhaul network on an AiMesh router)
    hidden: bool | None
    fronthaul_ssid: str | None  # the SSID clients see, from the router node's onboarding record
    channel: int | None  # configured; None when auto or not reported
    width: str | None  # the router's wl{n}_bw code
    security: str | None  # auth_mode_x, never a key
    clients: int | None  # attached to the router node on this band, guests included


class GuestRow(TypedDict):
    index: int  # the slot: wl{n}.{index}
    band: Band | None
    enabled: bool | None
    ssid: str | None
    lan_access: bool | None
    expires: int | None  # seconds, as the router's expire setting; None for no expiry


class WifiPayload(Envelope):
    radios: list[RadioRow]
    guest_networks: list[GuestRow]


def _text(values: Mapping[str, Any], key: str) -> str:
    value = values.get(key)
    return "" if value is None else str(value).strip()


def _on_off(values: Mapping[str, Any], key: str) -> bool | None:
    """True or False for the router's 1/0 or on/off; ``None`` when the key is missing or says something else."""
    value = _text(values, key).lower()
    return {"1": True, "on": True, "0": False, "off": False}.get(value)


def _count(values: Mapping[str, Any], key: str) -> int | None:
    text = _text(values, key)
    return int(text) if text.isdigit() else None


def _positive(values: Mapping[str, Any], key: str) -> int | None:
    number = _count(values, key)
    return number if number else None  # 0 is "auto" for a channel and "never" for an expiry


def _router_node(onboarding: Mapping[str, Any]) -> Mapping[str, Any] | None:
    nodes = onboarding.get("nodes") or []
    return nodes[0] if nodes and isinstance(nodes[0], Mapping) else None  # the router is listed first


def _clients_on(onboarding: Mapping[str, Any], router: Mapping[str, Any], band: Band) -> int:
    mac = _text(router, "mac").upper()
    attached: Mapping[str, list[str]] = (onboarding.get("attached") or {}).get(mac, {})
    return sum(len(macs) for key, macs in attached.items() if band_from_connection_key(key) == band)


async def build_wifi(data: RouterData, config: Config) -> WifiPayload:
    groups, fresh = await data.fetch("wifi")
    wlan: Mapping[str, Any] = groups["hook_wlan"]
    onboarding: Mapping[str, Any] = groups["onboarding"]
    router = _router_node(onboarding)  # ASSUMPTION AR-014: the router is the first node
    interfaces = _text(wlan, "wl_ifnames").split()

    # The radios the router names a band for (ASSUMPTION AR-003), in unit order.
    units = [n for n in _RADIO_UNITS if _text(wlan, f"wl{n}_nband")]
    bands = {n: band_from_nband(_text(wlan, f"wl{n}_nband")) for n in units}
    per_band = {band: sum(1 for b in bands.values() if b == band) for band in set(bands.values())}
    fronthaul = {
        band: _text(router, field)
        for band, field in _FRONTHAUL_FIELD.items()
        if router is not None and _text(router, field)
    }

    radios: list[RadioRow] = []
    guests: list[GuestRow] = []
    for n in units:
        band = bands[n]
        alone = band is not None and per_band[band] == 1
        radios.append(
            {
                "interface": interfaces[n] if n < len(interfaces) else None,
                "band": band,
                "enabled": _on_off(wlan, f"wl{n}_radio"),
                "ssid": _text(wlan, f"wl{n}_ssid") or None,
                "hidden": _on_off(wlan, f"wl{n}_closed"),
                "fronthaul_ssid": fronthaul.get(band) if alone and band is not None else None,
                "channel": _positive(wlan, f"wl{n}_channel"),
                "width": _text(wlan, f"wl{n}_bw") or None,  # ASSUMPTION AR-014: the router's code
                "security": _text(wlan, f"wl{n}_auth_mode_x") or None,
                "clients": _clients_on(onboarding, router, band) if alone and band is not None and router else None,
            }
        )
        for slot in _GUEST_SLOTS:
            prefix = f"wl{n}.{slot}_"
            ssid = _text(wlan, prefix + "ssid")
            if not ssid and not _text(wlan, prefix + "bss_enabled"):
                continue  # the router reports nothing for this slot
            if band is not None and ssid and ssid == fronthaul.get(band):  # ASSUMPTION AR-013
                continue  # the main network, not a guest network
            guests.append(
                {
                    "index": slot,
                    "band": band,
                    "enabled": _on_off(wlan, prefix + "bss_enabled"),
                    "ssid": ssid or None,
                    "lan_access": _on_off(wlan, prefix + "lanaccess"),
                    "expires": _positive(wlan, prefix + "expire"),
                }
            )
    return {**envelope(config, fresh), "radios": radios, "guest_networks": guests}


def register(mcp: MCPServer, ctx: AppContext) -> None:
    @mcp.tool(name="asusrouter_get_wifi", title="Get Wi-Fi settings", annotations=READ_ONLY)
    @tier("read")
    async def asusrouter_get_wifi() -> WifiPayload:
        """How the router's radios and guest networks are set.

        <use_case>
        Check each radio's band, channel, width, security mode, SSID, and client count, and which guest networks
        are on, with their LAN access and expiry.
        </use_case>

        <important_notes>
        - Read-only. Never returns a Wi-Fi password or any key.
        - The band comes from the router's own `nband`, not from the interface name or its position.
        - `ssid` is the radio's base network; on an AiMesh router that is the hidden backhaul network, and the name
          clients see is `fronthaul_ssid`.
        - `width` is the router's own code (not translated to MHz) and `channel` is null when set to auto.
        - `clients` counts clients attached to the router itself on that band, guests included; it is null when
          two radios share a band.
        - A null means the router did not report it.
        </important_notes>
        """
        return await run_read(ctx, lambda data: build_wifi(data, ctx.config))
