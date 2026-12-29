"""Typed errors: stable codes, details for callers, and nothing secret in the message."""

from __future__ import annotations

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from asusrouter_mcp import errors
from asusrouter_mcp.errors import (
    BackingOff,
    CaptchaRequired,
    ConfirmTokenExpired,
    ConfirmTokenMismatch,
    ConfirmTokenUnknown,
    ConfirmTokenUsed,
    CredentialsRefused,
    LockedOut,
    NotAllowed,
    NotConfigured,
    ParseFailed,
    ResetRequired,
    RouterError,
    TlsMismatch,
    Unreachable,
    WriteRefused,
    WritesDisabled,
)

FP = "ab" * 32


def test_stable_codes():
    codes = {
        NotConfigured: "not_configured",
        Unreachable: "unreachable",
        TlsMismatch: "tls_mismatch",
        CredentialsRefused: "credentials_refused",
        LockedOut: "locked_out",
        CaptchaRequired: "captcha_required",
        ResetRequired: "reset_required",
        ParseFailed: "parse_failed",
        BackingOff: "backing_off",
        NotAllowed: "not_allowed",
        WritesDisabled: "writes_disabled",
        WriteRefused: "write_refused",
        ConfirmTokenUnknown: "confirm_token_unknown",
        ConfirmTokenUsed: "confirm_token_used",
        ConfirmTokenExpired: "confirm_token_expired",
        ConfirmTokenMismatch: "confirm_token_mismatch",
    }
    for cls, code in codes.items():
        assert cls.code == code and issubclass(cls, RouterError)


def test_every_error_class_in_the_module_is_covered_and_codes_are_unique():
    classes = [
        c for c in vars(errors).values() if isinstance(c, type) and issubclass(c, RouterError) and c is not RouterError
    ]
    assert len(classes) == 16
    assert len({c.code for c in classes}) == 16


def test_router_errors_reach_the_model():
    # Only ToolError messages reach the model; any other exception becomes "Error executing tool".
    assert issubclass(RouterError, ToolError)


def test_details_and_messages():
    e = NotConfigured(["ASUSROUTER_HOST", "ASUSROUTER_PASSWORD"])
    assert e.detail == {"missing": ["ASUSROUTER_HOST", "ASUSROUTER_PASSWORD"]}
    assert "ASUSROUTER_HOST" in str(e) and "ASUSROUTER_PASSWORD" in str(e)

    e2 = TlsMismatch(FP)
    assert e2.detail == {"presented_sha256": FP} and FP in str(e2)
    assert "firmware" in str(e2)  # the likely cause, per the design

    assert LockedOut(120).detail == {"seconds": 120} and "120" in str(LockedOut(120))
    assert BackingOff(30).detail == {"seconds": 30} and "30" in str(BackingOff(30))
    assert ParseFailed("update_clients.asp").detail == {"endpoint": "update_clients.asp"}
    assert "update_clients.asp" in str(ParseFailed("update_clients.asp"))
    assert NotAllowed("apply.cgi").detail == {"endpoint": "apply.cgi"}
    assert Unreachable().detail == {} and CredentialsRefused().detail == {}


def test_messages_are_one_line():
    for e in (
        NotConfigured(["A"]),
        Unreachable(),
        TlsMismatch(FP),
        CredentialsRefused(),
        LockedOut(5),
        CaptchaRequired(),
        ResetRequired(),
        ParseFailed("x"),
        BackingOff(1),
        NotAllowed("y"),
        WritesDisabled(),
        WriteRefused(),
        ConfirmTokenUnknown(),
        ConfirmTokenUsed(),
        ConfirmTokenExpired(),
        ConfirmTokenMismatch(),
    ):
        assert "\n" not in str(e) and str(e)


def test_a_custom_message_replaces_the_default_but_keeps_code_and_detail():
    e = Unreachable("connection refused after 3 tries")
    assert str(e) == "connection refused after 3 tries" and e.code == "unreachable"


def test_can_be_raised_and_caught_as_the_base():
    with pytest.raises(RouterError) as info:
        raise LockedOut(60)
    assert info.value.code == "locked_out"


def test_as_dict_is_machine_readable():
    assert BackingOff(30).as_dict() == {"code": "backing_off", "message": str(BackingOff(30)), "seconds": 30}
