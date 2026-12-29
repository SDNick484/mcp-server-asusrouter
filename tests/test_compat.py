"""The contract with the asusrouter library's internals that parse.py relies on.

parse.py calls the library's endpoint readers directly, a coupling to internals. The ``<2.1`` pin plus these tests
and the fixture suite are the guard: a new minor version moves the pin only once all of them pass on it.
"""

from __future__ import annotations

from importlib.metadata import version

from asusrouter_mcp import parse
from asusrouter_mcp.allowlist import READ_ENDPOINTS
from asusrouter_mcp.parse import LIBRARY_REQUEST_TYPES

# What the library does for each read endpoint today: POST for everything except get_port_status.cgi, which it
# forces to GET. The client (plan Task 2) keeps its own copy and must match this.
EXPECTED_REQUEST_TYPES = {
    "ajax_onboarding.asp": "post",
    "update_clients.asp": "post",
    "get_port_status.cgi": "get",
    "detect_firmware.asp": "post",
    "ajax_status.xml": "post",
    "appGet.cgi": "post",
}


def test_version_is_inside_the_pin():
    major, minor, patch = (int(x) for x in version("asusrouter").split(".")[:3])
    assert (2, 0, 2) <= (major, minor, patch) < (2, 1, 0)


def test_library_request_types_cover_allowlist():
    assert set(LIBRARY_REQUEST_TYPES) >= READ_ENDPOINTS - {"login.cgi", "Logout.asp"}


def test_library_request_types_are_what_the_client_expects():
    assert dict(LIBRARY_REQUEST_TYPES) == EXPECTED_REQUEST_TYPES


def test_readers_exist_for_every_endpoint_the_library_still_reads():
    from asusrouter.modules.endpoint import AREndpoint, get_endpoint_reader

    for member in ("FETCH_ONBOARDING", "FETCH_PORT_STATUS", "FETCH_FIRMWARE_UPDATE", "FETCH_DATA"):
        assert callable(get_endpoint_reader(AREndpoint[member])), member


def test_the_two_dropped_readers_are_local():
    from asusrouter.modules.endpoint import AREndpoint

    local = {
        AREndpoint.FETCH_CLIENTS_UPDATE: parse._read_update_clients,
        AREndpoint.FETCH_DEVICEMAP: parse._read_devicemap,
    }
    assert dict(parse._LOCAL_READERS) == local
    assert parse._read_update_clients.__module__ == parse._read_devicemap.__module__ == parse.__name__
