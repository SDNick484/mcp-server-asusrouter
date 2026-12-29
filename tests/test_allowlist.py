"""The read allowlist: what the client may ask the router, and the deny rule for secrets."""

from __future__ import annotations

import pytest

from asusrouter_mcp.allowlist import (
    READ_ENDPOINTS,
    READ_HOOKS,
    READ_NVRAM_KEYS,
    SECRET_KEY,
    build_hook,
    check_request,
)
from asusrouter_mcp.errors import NotAllowed


def test_hook_outside_allowlist_refused():
    with pytest.raises(NotAllowed):
        build_hook([("netool", "")])


def test_no_allowlisted_key_is_secret_shaped():
    assert not [k for k in READ_NVRAM_KEYS if SECRET_KEY.search(k)]


@pytest.mark.parametrize(
    "key", ["wl0_wpa_psk", "wl1_radius_key", "wl0_key", "http_passwd", "serial_no", "wan0_pppoe_passwd"]
)
def test_secret_pattern_catches(key):
    assert SECRET_KEY.search(key)


@pytest.mark.parametrize("key", ["wl0_ssid", "wl2_nband", "productid", "wan0_ipaddr", "wl1.2_lanaccess"])
def test_secret_pattern_leaves_ordinary_keys_alone(key):
    assert not SECRET_KEY.search(key)


def test_secret_pattern_is_case_insensitive():
    assert SECRET_KEY.search("WL0_WPA_PSK") and SECRET_KEY.search("Http_Username")


def test_the_documented_endpoints_and_hooks_exactly():
    assert set(READ_ENDPOINTS) == {
        "login.cgi",
        "Logout.asp",
        "ajax_onboarding.asp",
        "update_clients.asp",
        "get_port_status.cgi",
        "detect_firmware.asp",
        "ajax_status.xml",
        "appGet.cgi",
    }
    assert set(READ_HOOKS) == {"nvram_get", "cpu_usage", "memory_usage", "netdev", "get_wan_unit", "get_clientlist"}


@pytest.mark.parametrize("endpoint", sorted(READ_ENDPOINTS))
def test_every_listed_endpoint_passes(endpoint):
    check_request(endpoint)


@pytest.mark.parametrize(
    "endpoint",
    [
        "apply.cgi",
        "applyapp.cgi",
        "netool.cgi",
        "set_ledg.cgi",
        "get_diag_x.cgi",
        "",
        "Login.cgi",
        "login.cgi?x=1",
        "/login.cgi",
        "../login.cgi",
    ],
)
def test_other_endpoints_refused(endpoint):
    with pytest.raises(NotAllowed) as info:
        check_request(endpoint)
    assert info.value.detail == {"endpoint": endpoint}


def test_hooks_only_ride_on_appget():
    check_request("appGet.cgi", [("cpu_usage", "appobj")])
    with pytest.raises(NotAllowed):
        check_request("update_clients.asp", [("cpu_usage", "appobj")])


def test_nvram_get_needs_an_allowlisted_key():
    key = sorted(READ_NVRAM_KEYS)[0]
    check_request("appGet.cgi", [("nvram_get", key)])
    with pytest.raises(NotAllowed):
        check_request("appGet.cgi", [("nvram_get", "wl0_wpa_psk")])
    with pytest.raises(NotAllowed):
        check_request("appGet.cgi", [("nvram_get", "some_unlisted_key")])


@pytest.mark.parametrize("arg", ["a);nvram_get(wl0_wpa_psk", "x;y", "x y", "a(b", "a\nb", "a&b=c", "../x", "%3b"])
def test_hook_arguments_cannot_smuggle_a_second_call(arg):
    with pytest.raises(NotAllowed):
        check_request("appGet.cgi", [("cpu_usage", arg)])
    with pytest.raises(NotAllowed):
        build_hook([("cpu_usage", arg)])


def test_the_client_list_hook_is_allowed_bare_only():
    """Spec 5.2: ``get_clientlist`` takes no argument, so any argument is refused, a well-formed one included."""
    check_request("appGet.cgi", [("get_clientlist", "")])
    assert build_hook([("get_clientlist", "")]) == "hook=get_clientlist()"
    for argument in ("appobj", "0", "AABBCC000001", "x;y"):
        with pytest.raises(NotAllowed):
            check_request("appGet.cgi", [("get_clientlist", argument)])
        with pytest.raises(NotAllowed):
            build_hook([("get_clientlist", argument)])


@pytest.mark.parametrize(
    "hook", ["get_clientlist_from_json_database", "get_cfg_clientlist", "get_allclientlist", "Get_Clientlist"]
)
def test_the_neighbouring_client_hooks_are_not_allowed(hook):
    with pytest.raises(NotAllowed):
        check_request("appGet.cgi", [(hook, "")])


def test_one_bad_call_refuses_the_whole_request():
    with pytest.raises(NotAllowed):
        check_request("appGet.cgi", [("cpu_usage", "appobj"), ("netool", "")])


def test_build_hook_shape():
    assert build_hook([("nvram_get", "productid"), ("nvram_get", "firmver")]) == (
        "hook=nvram_get(productid);nvram_get(firmver)"
    )
    assert build_hook([("get_wan_unit", "")]) == "hook=get_wan_unit()"
    assert (
        build_hook([("cpu_usage", "appobj"), ("memory_usage", "appobj")])
        == "hook=cpu_usage(appobj);memory_usage(appobj)"
    )


def test_build_hook_refuses_nothing_to_ask():
    with pytest.raises(NotAllowed):
        build_hook([])


def test_key_lists_cover_what_the_design_names():
    for key in ("productid", "firmver", "buildno", "extendno", "label_mac", "lan_hwaddr", "odmpid", "wl_ifnames"):
        assert key in READ_NVRAM_KEYS
    for n in range(4):
        for suffix in ("nband", "radio", "ssid", "channel", "chanspec", "bw", "closed", "auth_mode_x", "crypto"):
            assert f"wl{n}_{suffix}" in READ_NVRAM_KEYS
        for m in range(1, 4):
            for suffix in ("bss_enabled", "lanaccess", "expire", "ssid"):
                assert f"wl{n}.{m}_{suffix}" in READ_NVRAM_KEYS
    assert "wan0_ipaddr" in READ_NVRAM_KEYS and "wan1_proto" in READ_NVRAM_KEYS


def test_a_fifth_radio_is_not_requested():
    assert "wl4_nband" not in READ_NVRAM_KEYS and "wl0.4_ssid" not in READ_NVRAM_KEYS
