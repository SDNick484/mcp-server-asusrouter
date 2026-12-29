"""Confirm tokens: what ties the call that changes the router to the preview that was shown before it (spec section 11).

A preview issues a token bound to three things: the tool, its arguments, and a digest of the state the preview saw and
the change it proposed. The confirming call redeems it. A token:

- works once. Presenting it spends it, whatever the outcome, before anything is awaited: two calls that present the
  same token together cannot both pass.
- is good for ``TOKEN_TTL`` seconds.
- is refused, and spent, when the tool or any argument differs from the preview's.

Tokens live in memory only, so a restart forgets them all. Only their SHA-256 is kept, never the token, and nothing here
logs one. Should a library log one (the MCP SDK logs messages at debug level), the pattern registered below masks it,
even with log redaction off.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from .errors import ConfirmTokenExpired, ConfirmTokenMismatch, ConfirmTokenUnknown, ConfirmTokenUsed
from .logsafe import register_custom_pattern

TOKEN_TTL: Final = 120.0
MAX_PENDING: Final = 16  # outstanding previews; past it the oldest is forgotten, so memory stays bounded
_PREFIX: Final = "confirm-"

# The prefix is there so this can find a token wherever it turns up in a log line.
register_custom_pattern(re.compile(_PREFIX + r"[A-Za-z0-9_-]{20,}"), "[confirm token redacted]")


def digest(value: Any) -> str:
    """SHA-256 of ``value`` as canonical JSON. Anything JSON cannot carry is a ``TypeError``, never a guess."""
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def _key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", errors="replace")).hexdigest()


@dataclass(frozen=True)
class _Pending:
    tool: str
    args: str  # digest of the arguments
    seen: str  # digest of the state and the proposed change
    expires: float


class Confirmations:
    """The outstanding confirm tokens of one server process."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._pending: dict[str, _Pending] = {}  # in the order issued
        self._spent: dict[str, float] = {}  # token hash -> when to forget it; tells "used" from "unknown"

    def issue(self, tool: str, args: Mapping[str, object], seen: str) -> str:
        """A new token for calling ``tool`` with ``args`` while the state still digests to ``seen``."""
        self._prune()
        while len(self._pending) >= MAX_PENDING:
            del self._pending[next(iter(self._pending))]
        token = _PREFIX + secrets.token_urlsafe(24)
        self._pending[_key(token)] = _Pending(tool, digest(dict(args)), seen, self._clock() + TOKEN_TTL)
        return token

    def redeem(self, token: str, tool: str, args: Mapping[str, object]) -> str:
        """Spend ``token`` and return the digest it was issued for, or raise one of the ``ConfirmToken`` errors."""
        key = _key(token)
        now = self._clock()
        pending = self._pending.pop(key, None)
        if pending is None:
            used = key in self._spent
            self._prune()
            raise ConfirmTokenUsed() if used else ConfirmTokenUnknown()
        self._spent[key] = now + TOKEN_TTL
        self._prune()
        if now >= pending.expires:
            raise ConfirmTokenExpired()
        if pending.tool != tool or pending.args != digest(dict(args)):
            raise ConfirmTokenMismatch()
        return pending.seen

    def _prune(self) -> None:
        """Forget spent tokens past their time, and pending ones long enough expired that nobody is still asking."""
        now = self._clock()
        self._spent = {k: until for k, until in self._spent.items() if now < until}
        self._pending = {k: p for k, p in self._pending.items() if now < p.expires + TOKEN_TTL}
