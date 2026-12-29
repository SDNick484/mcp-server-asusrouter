"""``asusrouter_set_guest_network`` (``write_tools/guest.py``) against a fake router that can be written to.

What the fake router does with a change (it saves the fields and names the service) is this repo's model of the router.
No capture has ``sdn_rl``, ``rc_support``, or an ``apg{n}`` setting, so every value here is made up in the form the
asusrouter library reads (2.0.3, ``modules/network/sdn.py``). That is what ASSUMPTION AR-022 records as unconfirmed."""

from __future__ import annotations

import json
import logging

import pytest
from asusrouter.modules.network import sdn
from asusrouter.modules.network.enums import ARNetworkBackend, ARNetworkType
from asusrouter.modules.network.handle import ARNetworkHandle
from asusrouter.modules.service.action import build_service_request
from asusrouter.modules.support.flag import ARSupportValue

from asusrouter_mcp.allowlist import SECRET_KEY
from asusrouter_mcp.derive import is_guest
from asusrouter_mcp.write_tools import guest

from .fixtureset import bundle

pytestmark = pytest.mark.anyio

TOOL = "asusrouter_set_guest_network"
SSID = "example-ssid-2"

DEFAULT = "<0>DEFAULT>1>0>0>0>0>0>0>0>0>0>0>0>0"
LEGACY = "<1>LEGACY>1>0>0>1>0>0>0>0>0>0>0>0>0"
MAIN = "<3>MAINFH>1>0>0>1>0>0>0>0>0>0>0>0>0"  # its AP group is apm1, not the guest's apg1
IOT = "<6>IoT>1>52>1>2>0>0>0>0>0>0>0>0>0>WEB"
GUEST = "<7>Guest>0>53>2>4>0>0>0>0>0>0>0>0>0>WEB>"
RL = DEFAULT + LEGACY + MAIN + IOT + GUEST


def group(n: int, ssid: str, enable: str = "1", timesched: str = "0") -> dict[str, str]:
    return {f"apg{n}_enable": enable, f"apg{n}_ssid": ssid, f"apg{n}_timesched": timesched}


def settings(**changed: str) -> dict[str, str]:
    """A router with five profiles: the guest network ``SSID`` (profile 1, on) and ``example-ssid-3`` (7, off)."""
    return {
        "rc_support": "mssid 2.4G 5G update mtlancfg",
        "sdn_rl": RL,
        **group(1, SSID),
        **group(2, "example-ssid-7"),
        **group(4, "example-ssid-3", enable="0"),
        **changed,
    }


# --- which family the tested firmware is of ------------------------------------------------------------------------


@pytest.mark.parametrize("profile", ["healthy", "stale_node"])
def test_the_captured_firmware_files_its_clients_under_network_profiles(profile):
    # ASSUMPTION AR-022: the captures (3.0.0.6.102) have no sdn_rl and no mtlancfg, but every client the router places
    # carries a profile index and type, and the guests are in a LEGACY one. That is why only this family is built.
    clients = [r for r in bundle(profile).update_clients.values() if r.get("sdn_type")]
    assert {r["sdn_type"] for r in clients if is_guest(r) and r.get("ssid")} == {"LEGACY"}
    assert {r["sdn_idx"] for r in clients if r["sdn_type"] == "LEGACY"} == {"1"}
    assert {r["sdn_idx"] for r in clients if r["sdn_type"] == "MAINFH"} == {"3", "4", "5"}


# --- on and off ----------------------------------------------------------------------------------------------------


async def test_off_changes_one_flag_of_one_entry_and_its_ap_group(write_rig):
    rig = await write_rig(nvram=settings())
    preview = await rig.call(TOOL, ssid=SSID, on=False)
    after = DEFAULT + LEGACY.replace("LEGACY>1", "LEGACY>0") + MAIN + IOT + GUEST
    assert preview["status"] == "preview" and rig.router.writes == []
    assert preview["current"] == {
        "ssid": SSID,
        "profile": 1,
        "profile_enabled": "on",
        "access_points_enabled": "on",
        "schedule": "none",
    }
    assert preview["changes"] == [
        {"setting": "profile_enabled", "before": "on", "after": "off"},
        {"setting": "access_points_enabled", "before": "on", "after": "off"},
    ]
    assert preview["request"] == {
        "service": "restart_wireless;restart_sdn 1",
        "sdn_rl": after,
        "apg1_enable": "0",
    }
    assert "every Wi-Fi device" in preview["effect"] and "main" in preview["effect"]
    done = await rig.call(TOOL, ssid=SSID, on=False, confirm_token=preview["confirm_token"])
    assert done["status"] == "applied" and done["current"]["profile_enabled"] == "off"
    assert rig.router.writes == [
        {
            "action_mode": "apply",
            "rc_service": "restart_wireless;restart_sdn 1",
            "sdn_rl": after,
            "apg1_enable": "0",
        }
    ]


async def test_on_and_back_leaves_the_list_as_it_was(write_rig):
    rig = await write_rig(nvram=settings())
    before = dict(rig.router.nvram)
    assert (await rig.confirm(TOOL, ssid="example-ssid-3", on=True))["status"] == "applied"
    assert rig.router.writes[0]["rc_service"] == "restart_wireless;restart_sdn 7"
    assert rig.router.nvram["sdn_rl"] == RL.replace("Guest>0", "Guest>1")
    assert rig.router.nvram["apg4_enable"] == "1"
    assert (await rig.confirm(TOOL, ssid="example-ssid-3", on=False))["status"] == "applied"
    assert rig.router.nvram == before


@pytest.mark.parametrize(("ssid", "on"), [(SSID, True), ("example-ssid-3", False), (f"  {SSID} ", True)])
async def test_already_so_sends_nothing(write_rig, ssid, on):
    rig = await write_rig(nvram=settings())
    answer = await rig.call(TOOL, ssid=ssid, on=on)
    assert answer["status"] == "no_change" and "confirm_token" not in answer and rig.router.writes == []


@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize(("row", "ap"), [("1", "0"), ("0", "1")])
async def test_two_flags_that_disagree_are_shown_and_both_set(write_rig, on, row, ap):
    rig = await write_rig(nvram=settings(sdn_rl=RL.replace("LEGACY>1", f"LEGACY>{row}"), apg1_enable=ap))
    preview = await rig.call(TOOL, ssid=SSID, on=on)
    wanted = "1" if on else "0"
    assert len(preview["changes"]) == 1  # only the one that is not as asked
    assert preview["request"]["apg1_enable"] == wanted and f"LEGACY>{wanted}" in preview["request"]["sdn_rl"]


async def test_a_change_that_only_half_took_is_not_called_applied(write_rig):
    rig = await write_rig(nvram=settings())

    def keep_the_list(fields: dict[str, str]) -> None:
        fields["sdn_rl"] = RL

    rig.router.on_write = keep_the_list
    done = await rig.confirm(TOOL, ssid=SSID, on=False)
    assert done["status"] == "not_applied"
    assert (done["current"]["profile_enabled"], done["current"]["access_points_enabled"]) == ("on", "off")


async def test_the_encoded_separators_are_decoded_and_every_other_entry_is_kept(write_rig):
    # ASSUMPTION AR-022: nvram_get may encode the separators (asusrouter 2.0.3, tools/readers/nvram_list.py decode).
    rig = await write_rig(nvram=settings(sdn_rl=RL.replace("<", "&#60").replace(">", "&#62")))
    done = await rig.confirm(TOOL, ssid=SSID, on=False)
    assert done["status"] == "applied"
    assert rig.router.writes[0]["sdn_rl"] == RL.replace("LEGACY>1", "LEGACY>0")


async def test_an_entry_changed_since_the_preview_is_not_overwritten(write_rig):
    rig = await write_rig(nvram=settings())
    token = (await rig.call(TOOL, ssid=SSID, on=False))["confirm_token"]
    rig.router.nvram["sdn_rl"] = RL.replace("IoT>1", "IoT>0")
    answer = await rig.call(TOOL, ssid=SSID, on=False, confirm_token=token)
    assert answer["status"] == "state_changed" and rig.router.writes == []
    assert "IoT>0" in answer["request"]["sdn_rl"]


@pytest.mark.parametrize(("raw", "shown"), [("1", "weekly"), ("2", "one time"), ("", "unknown"), ("9", "unknown")])
async def test_a_schedule_is_shown_and_left_alone(write_rig, raw, shown):
    rig = await write_rig(nvram=settings(apg4_timesched=raw))
    preview = await rig.call(TOOL, ssid="example-ssid-3", on=True)
    assert preview["current"]["schedule"] == shown and "schedule" in preview["effect"]
    assert set(preview["request"]) == {"service", "sdn_rl", "apg4_enable"}


# --- what it refuses, with nothing sent ----------------------------------------------------------------------------


async def refused(rig, **args) -> str:
    message = await rig.error(TOOL, **{"ssid": SSID, "on": False, **args})
    assert message.startswith("write_refused: ") and "Nothing was changed." in message
    assert rig.router.writes == []
    return message


async def test_firmware_without_network_profiles_is_refused(write_rig):
    # The other family: wl{u}.{s}_bss_enabled per band (asusrouter 2.0.3, modules/network/legacy.py). Not built.
    rig = await write_rig(nvram={"rc_support": "mssid 2.4G 5G update", "sdn_rl": "", "wl0.2_bss_enabled": "1"})
    assert "per band" in await refused(rig)


@pytest.mark.parametrize(
    ("support", "rl"),
    [
        ("mssid 2.4G 5G", RL),  # profiles, on firmware that does not say it uses them
        ("mssid mtlancfg", ""),  # says it does, and has none
        ("mssid mtlancfg_x", RL),  # a longer word is not the word
        ("", ""),
        ("", RL),
    ],
)
async def test_a_router_whose_family_cannot_be_told_is_refused(write_rig, support, rl):
    rig = await write_rig(nvram=settings(rc_support=support, sdn_rl=rl))
    assert "cannot tell" in await refused(rig)


async def test_a_router_that_does_not_answer_for_the_profiles_is_an_error(write_rig):
    nvram = settings()
    del nvram["sdn_rl"]
    rig = await write_rig(nvram=nvram)
    await rig.error(TOOL, ssid=SSID, on=False)
    assert rig.router.writes == []


@pytest.mark.parametrize(
    "rl",
    [
        RL[1:],  # does not start with a separator
        RL + "<",  # an empty entry, which the library would drop
        RL + "<8>Guest>1",  # an entry too short to have an AP group
        RL.replace("IoT>1", "IoT>2"),  # another entry's flag is neither on nor off
        RL.replace("IoT>1", "IoT>"),
        RL.replace("<6>", "<>"),
        RL.replace("<6>", "<06>"),
        RL.replace("WEB", "it's"),  # a character the request may not carry
        RL.replace("WEB", "a&#38b"),
        RL.replace("WEB", "a\nb"),
        RL + "\n",
        RL + LEGACY,  # one index, twice
        "nonsense",
    ],
)
async def test_a_list_that_cannot_be_kept_byte_for_byte_is_refused(write_rig, rl):
    rig = await write_rig(nvram=settings(sdn_rl=rl))
    assert "sdn_rl" in await refused(rig)


@pytest.mark.parametrize("ssid", ["example-ssid-1", "example-ssid-7", "EXAMPLE-SSID-2", "no such network", " "])
async def test_only_an_existing_guest_network_is_switched(write_rig, ssid):
    # The main network, an IoT one, another spelling, an unknown one, and nothing. The name is not repeated.
    rig = await write_rig(nvram=settings())
    message = await refused(rig, ssid=ssid)
    assert "asusrouter_get_wifi" in message and (not ssid.strip() or ssid not in message)


async def test_a_blank_name_does_not_match_a_network_without_one(write_rig):
    rig = await write_rig(nvram=settings(apg1_ssid=""))
    await refused(rig, ssid=" ")


@pytest.mark.parametrize(
    "kind", [m.value for m in ARNetworkType if m not in (ARNetworkType.GUEST, ARNetworkType.LEGACY)]
)
async def test_no_other_kind_of_profile_is_ever_a_guest_network(write_rig, kind):
    rig = await write_rig(nvram=settings(sdn_rl=RL.replace("LEGACY", kind)))
    await refused(rig)


async def test_two_guest_networks_with_one_name_are_refused(write_rig):
    rig = await write_rig(nvram=settings(apg4_ssid=SSID))
    assert "more than one" in await refused(rig)


async def test_an_ap_group_another_profile_shares_is_refused(write_rig):
    rig = await write_rig(nvram=settings(sdn_rl=RL.replace("IoT>1>52>1>2", "IoT>1>52>1>1")))
    assert "shares" in await refused(rig)


@pytest.mark.parametrize("value", ["", "2", "on"])
async def test_an_ap_group_flag_that_is_neither_on_nor_off_is_refused(write_rig, value):
    rig = await write_rig(nvram=settings(apg1_enable=value))
    assert "neither on nor off" in await refused(rig)


@pytest.mark.parametrize("entry", ["<1>LEGACY>1>0>0>0", "<1>LEGACY>1>0>0>17", "<17>LEGACY>1>0>0>1", "<1>LEGACY>1>0>0>"])
async def test_a_profile_out_of_the_templates_reach_is_refused(write_rig, entry):
    rig = await write_rig(nvram=settings(sdn_rl=RL.replace("<1>LEGACY>1>0>0>1", entry)))
    assert "could not be read" in await refused(rig)


# --- the templates, and secrets ------------------------------------------------------------------------------------


@pytest.mark.parametrize("on", [True, False])
async def test_the_request_is_the_librarys(write_rig, on):
    # ASSUMPTION AR-022: the same service, list, and fields as asusrouter 2.0.3 for a list in its plain form.
    rig = await write_rig(
        nvram=settings(sdn_rl=RL.replace("LEGACY>1", f"LEGACY>{int(not on)}"), apg1_enable=str(int(not on)))
    )
    current = rig.router.nvram["sdn_rl"]
    kind, handle, _ = sdn._parse_sdn_rl(current)[0]
    assert kind is ARNetworkType.LEGACY
    assert handle == ARNetworkHandle(backend=ARNetworkBackend.SDN, sdn_idx=1, ap_prefix="apg", ap_idx=1)
    services, arguments = sdn.build_toggle_payload(current, handle, on)
    await rig.confirm(TOOL, ssid=SSID, on=on)
    theirs = json.loads(build_service_request(services, arguments=arguments))
    assert rig.router.writes == [{key: str(value) for key, value in theirs.items()}]
    assert ARSupportValue.SDN.value == guest.PROFILES_FLAG


def test_the_templates_can_only_switch():
    for action in guest.ACTIONS:
        fields = set(action.params)
        (enable,) = fields - {"sdn_rl"}
        assert action.params[enable] == "[01]" and enable.startswith("apg") and enable.endswith("_enable")
        assert not action.fixed and not action.disruptive
        assert not [key for key in (*action.reads, *action.params) if SECRET_KEY.search(key) or "security" in key]


async def test_neither_the_name_nor_a_value_is_logged(write_rig, caplog):
    caplog.set_level(logging.DEBUG, logger="asusrouter_mcp")
    rig = await write_rig(nvram=settings())
    await rig.confirm(TOOL, ssid=SSID, on=False)
    assert "guest.set" in caplog.text and SSID not in caplog.text and "LEGACY" not in caplog.text
