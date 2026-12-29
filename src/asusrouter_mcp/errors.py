"""Errors a tool call, the client, or the doctor can end with.

Each has a stable ``code`` and a ``detail`` dict a caller can act on. They subclass the SDK's ToolError
because only ToolError messages reach the model: any other exception is reported as just "Error executing
tool <name>", which would hide advice like "set ASUSROUTER_HOST". Messages are one line and carry no
response bodies, credentials, or tokens: only names, counts, and the router's presented fingerprint
(which is not secret).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError


class RouterError(ToolError):
    """A problem the model (and user) can act on. Subclasses set ``code``."""

    code: str = "router_error"
    default_message: str = "The router could not be queried."

    def __init__(self, message: str | None = None, **detail: object) -> None:
        super().__init__(message or self.default_message)
        self.detail: dict[str, object] = dict(detail)

    def as_dict(self) -> dict[str, Any]:
        """Machine-readable form: the code, the message, and the detail fields."""
        return {"code": self.code, "message": str(self), **self.detail}


class NotConfigured(RouterError):
    code = "not_configured"

    def __init__(self, missing: Sequence[str], message: str | None = None) -> None:
        names = list(missing)
        super().__init__(
            message or f"Not configured: set {', '.join(names) or 'the ASUSROUTER_* variables'}.", missing=names
        )


class Unreachable(RouterError):
    code = "unreachable"
    default_message = "The router is not answering: it is off, unreachable, or the host or port is wrong."


class TlsMismatch(RouterError):
    code = "tls_mismatch"

    def __init__(self, presented_sha256: str, message: str | None = None) -> None:
        super().__init__(
            message
            or (
                f"The router presented a TLS certificate with SHA-256 {presented_sha256}, which is not the pinned one. "
                "The most likely cause is a firmware update regenerating the certificate: check the router before "
                "updating ASUSROUTER_TLS_SHA256."
            ),
            presented_sha256=presented_sha256,
        )


class CredentialsRefused(RouterError):
    code = "credentials_refused"
    default_message = "The router refused the configured username or password. Not retrying until the config changes."


class LockedOut(RouterError):
    code = "locked_out"

    def __init__(self, seconds: int, message: str | None = None) -> None:
        super().__init__(message or f"The router has locked the login out for {seconds} s.", seconds=seconds)


class CaptchaRequired(RouterError):
    code = "captcha_required"
    default_message = "The router wants a captcha before it accepts another login. Log in once from a browser."


class ResetRequired(RouterError):
    code = "reset_required"
    default_message = "The router requires the admin password to be reset before it accepts logins."


class ParseFailed(RouterError):
    code = "parse_failed"

    def __init__(self, endpoint: str, message: str | None = None) -> None:
        super().__init__(message or f"Could not read the router's answer from {endpoint}.", endpoint=endpoint)


class BackingOff(RouterError):
    code = "backing_off"

    def __init__(self, seconds: int, message: str | None = None) -> None:
        super().__init__(message or f"Backing off after failures; next attempt in {seconds} s.", seconds=seconds)


class NotAllowed(RouterError):
    code = "not_allowed"

    def __init__(self, endpoint: str, message: str | None = None) -> None:
        super().__init__(message or f"{endpoint!r} is not on the read allowlist; nothing was sent.", endpoint=endpoint)


# --- writes (spec section 11). None of these says what the token or the refused value was. -------------------------

_NEW_PREVIEW = "Nothing was changed. Call the tool again without confirm_token for a new preview."


class WritesDisabled(RouterError):
    code = "writes_disabled"
    default_message = "Changes to the router are switched off (ASUSROUTER_ENABLE_WRITES). Nothing was changed."


class WriteRefused(RouterError):
    """A write tool will not make this change: say why in the message, and what to do instead."""

    code = "write_refused"
    default_message = "This change is refused. Nothing was changed."


class ConfirmTokenUnknown(RouterError):
    code = "confirm_token_unknown"
    default_message = f"This confirm_token was not issued by this server, or it is long expired. {_NEW_PREVIEW}"


class ConfirmTokenUsed(RouterError):
    code = "confirm_token_used"
    default_message = (
        "This confirm_token was already used: each one works once, and the call that used it may have changed the "
        "router. This call changed nothing. Call the tool again without confirm_token to see the current state."
    )


class ConfirmTokenExpired(RouterError):
    code = "confirm_token_expired"
    default_message = f"This confirm_token is older than 2 minutes. {_NEW_PREVIEW}"


class ConfirmTokenMismatch(RouterError):
    code = "confirm_token_mismatch"
    default_message = f"This confirm_token was issued for another tool or other arguments. {_NEW_PREVIEW}"
