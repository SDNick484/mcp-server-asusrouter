"""Configuration: never raises, names (never values) what is missing, normalises the TLS pin."""

from __future__ import annotations

import pytest

from asusrouter_mcp.config import Config, load_config

PIN = "4C:43:6D" + ":00" * 29
BASE_NO_PIN = {
    "ASUSROUTER_HOST": "router.example.com",
    "ASUSROUTER_USERNAME": "admin",
    "ASUSROUTER_PASSWORD": "hunter2",
}
BASE = {**BASE_NO_PIN, "ASUSROUTER_TLS_SHA256": PIN}


def test_missing_required_vars_listed_not_raised():
    c = load_config({})
    assert set(c.problems) >= {"ASUSROUTER_HOST", "ASUSROUTER_USERNAME", "ASUSROUTER_PASSWORD", "ASUSROUTER_TLS_SHA256"}
    assert (c.host, c.username, c.password, c.tls_sha256) == (None, None, None, None)


def test_complete_config_has_no_problems_and_the_documented_defaults():
    c = load_config(BASE)
    assert c.problems == ()
    assert (c.host, c.username, c.port) == ("router.example.com", "admin", 8443)
    assert (c.allow_insecure_http, c.show_wan_addresses, c.system_label) == (False, False, "default")


def test_pin_normalised():
    c = load_config({**BASE, "ASUSROUTER_TLS_SHA256": "4C:43:6D" + ":00" * 29})
    assert c.tls_sha256 == "4c436d" + "00" * 29


def test_pin_without_colons_and_with_whitespace_is_accepted():
    c = load_config({**BASE, "ASUSROUTER_TLS_SHA256": "  " + ("AB" * 32) + "\n"})
    assert c.tls_sha256 == "ab" * 32 and c.problems == ()


@pytest.mark.parametrize("pin", ["not-hex", "ab" * 31, "ab" * 33, "zz" * 32])
def test_malformed_pin_is_a_problem_naming_the_variable_only(pin):
    c = load_config({**BASE, "ASUSROUTER_TLS_SHA256": pin})
    assert "ASUSROUTER_TLS_SHA256" in c.problems
    assert c.tls_sha256 is None
    assert pin not in " ".join(c.problems)  # a problem names the variable, never the value


def test_insecure_http_drops_pin_requirement():
    c = load_config({**BASE_NO_PIN, "ASUSROUTER_ALLOW_INSECURE_HTTP": "true"})
    assert "ASUSROUTER_TLS_SHA256" not in c.problems
    assert c.allow_insecure_http is True and c.problems == ()


def test_password_never_in_repr():
    c = load_config({**BASE, "ASUSROUTER_PASSWORD": "s3cret"})
    assert "s3cret" not in repr(c) and "s3cret" not in str(c)
    assert c.password == "s3cret"


def test_problems_never_contain_values():
    c = load_config({"ASUSROUTER_HOST": "router.example.com", "ASUSROUTER_PORT": "banana"})
    assert "router.example.com" not in " ".join(c.problems) and "banana" not in " ".join(c.problems)


def test_http_defaults():
    c = load_config(BASE)
    assert (c.http_bind, c.http_port, c.http_path) == ("127.0.0.1", 8709, "/asusrouter/mcp")


def test_http_overrides_from_the_shared_variables():
    c = load_config({**BASE, "MCP_HTTP_BIND": "0.0.0.0", "MCP_HTTP_PORT": "9001", "MCP_HTTP_PATH": "/x/mcp"})
    assert (c.http_bind, c.http_port, c.http_path) == ("0.0.0.0", 9001, "/x/mcp")


def test_bad_numbers_fall_back_and_are_reported():
    c = load_config({**BASE, "ASUSROUTER_PORT": "banana", "MCP_HTTP_PORT": "70000"})
    assert (c.port, c.http_port) == (8443, 8709)
    assert {"ASUSROUTER_PORT", "MCP_HTTP_PORT"} <= set(c.problems)


@pytest.mark.parametrize(
    ("raw", "expected"), [("1", True), ("YES", True), (" on ", True), ("0", False), ("", False), ("nope", False)]
)
def test_booleans(raw, expected):
    assert load_config({**BASE, "ASUSROUTER_SHOW_WAN_ADDRESSES": raw}).show_wan_addresses is expected


def test_label_is_carried_and_blank_means_default():
    assert load_config({**BASE, "ASUSROUTER_SYSTEM_LABEL": "main"}).system_label == "main"
    assert load_config({**BASE, "ASUSROUTER_SYSTEM_LABEL": "  "}).system_label == "default"


def test_write_flags_are_off_by_default_and_each_is_its_own():
    c = load_config(BASE)
    assert (c.enable_writes, c.enable_disruptive) == (False, False)
    c = load_config({**BASE, "ASUSROUTER_ENABLE_WRITES": "true"})
    assert (c.enable_writes, c.enable_disruptive) == (True, False)
    c = load_config({**BASE, "ASUSROUTER_ENABLE_DISRUPTIVE": "true"})
    assert (c.enable_writes, c.enable_disruptive) == (False, True)
    assert c.problems == ()


@pytest.mark.parametrize("raw", ["", " ", "0", "false", "no", "off", "ture", "enabled", "2"])
def test_a_write_flag_that_is_not_plainly_on_is_off(raw):
    c = load_config({**BASE, "ASUSROUTER_ENABLE_WRITES": raw, "ASUSROUTER_ENABLE_DISRUPTIVE": raw})
    assert (c.enable_writes, c.enable_disruptive) == (False, False)
    assert c.problems == ()


def test_config_is_frozen():
    c = load_config(BASE)
    with pytest.raises(AttributeError):
        c.host = "other"  # type: ignore[misc]
    assert isinstance(c, Config)


def test_blank_values_count_as_missing():
    c = load_config({**BASE, "ASUSROUTER_HOST": "  ", "ASUSROUTER_USERNAME": ""})
    assert {"ASUSROUTER_HOST", "ASUSROUTER_USERNAME"} <= set(c.problems)
    assert c.host is None and c.username is None
