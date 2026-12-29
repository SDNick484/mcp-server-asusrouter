"""The write framework: the one path by which this server changes the router (spec section 11).

Nothing imports this module unless ``ASUSROUTER_ENABLE_WRITES`` is on (``context.make_context``). Without the flag there
is no write tool, no write allowlist, and no write method: the client is a plain ``RouterClient``, which cannot address
the write endpoint. This is the only file in the package that may name that endpoint or the request fields that select
what the router runs (``tests/test_guardrails.py``).

What a change is made of:

- A ``WriteAction`` is one named action with a fixed template: a constant service and mode, constant fields, and
  parameters that must all be given, each with the pattern its whole value must match. There is no generic nvram set, no
  service taken from a caller, and no passthrough. A write tool's module declares its actions as constants
  (``ACTIONS``).
- The ``WriteAllowlist`` is built from the enabled tools' actions, and is separate from the read allowlist
  (``allowlist.py``), which it does not widen. It builds every request ``WritingClient`` sends, and refuses anything
  else before a socket is touched. It also lists the nvram keys an action reads its state from.
- ``run_write`` is the body of every write tool. The tool gives it a *plan function*, which reads the state fresh and
  says what would change (``Plan``), and the framework does the rest:

  1. Without ``confirm_token``: plan from a fresh, uncached read, and return the preview with a token (``confirm.py``).
  2. With one: spend the token (a used, expired, unknown, or mismatched one is a typed error), plan again from a fresh
     read, and if anything differs from the preview refuse with ``state_changed`` and a new preview.
  3. Send the request once. It is never retried: a write whose answer was lost may have been carried out.
  4. Drop the cached answers, read back by planning again, and report whether the plan now has nothing to change.

Changes are made one at a time, so nothing slips between a re-read and its read-back in this process. The deny rule
(``allowlist.SECRET_KEY``) applies to every field and key a template names, to every state read, and to what a preview
shows. Logs name the tool, the action, and the outcome: never a token, an argument, a value, or a body.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Annotated, Any, Final, Literal, NamedTuple, NotRequired

from pydantic import Field
from typing_extensions import TypedDict

from .allowlist import SECRET_KEY
from .cache import Freshness, TtlCache
from .client import (
    _EXPIRED_STATUS,
    _OK_STATUS,
    HOOK,
    RouterClient,
    _error_status,
    _json_object,
    _looks_like_login_page,
    _Transport,
)
from .config import Config
from .confirm import TOKEN_TTL, Confirmations, digest
from .context import AppContext, require_data
from .data import RouterData
from .errors import NotAllowed, ParseFailed, RouterError, WritesDisabled
from .parse import parse_hook, strip_secrets
from .reads.common import Envelope, envelope, tool_error

log = logging.getLogger(__name__)

# ASSUMPTION AR-018: the endpoint, the shape of the request, and what its answer means.
WRITE_ENDPOINT: Final = "applyapp.cgi"
_SERVICE_FIELD: Final = "rc_service"
_MODE_FIELD: Final = "action_mode"

# Waits before each read-back, in seconds, unless the action sets its own. ASSUMPTION AR-019: that this is long enough.
READ_BACK: Final = (1.0, 3.0, 6.0)
MAX_READ_BACK: Final = 30.0  # the longest an action may keep a tool call waiting, in all
MAX_VALUE: Final = 8192

_FIELD = re.compile(r"[A-Za-z0-9_.]+")
# Plain words, each with at most one number after one space ("restart_sdn 3"). The number is a constant of the template
# like the word: a tool that needs several has one action for each.
_SERVICE = re.compile(r"[a-z0-9_]+( [0-9]{1,3})?(;[a-z0-9_]+( [0-9]{1,3})?)*")
_MODE = re.compile(r"[a-z_]+")
# What any value may hold, before the parameter's own pattern narrows it. No quote or backslash, so a value cannot end
# its place in the request; no $, backtick, &, |, ;, or control character, because the router's scripts read these
# values back. A value that needs one (a rule list with an odd name in it) is refused rather than escaped by guesswork.
_VALUE = re.compile(r"[A-Za-z0-9 _.,:<>/+*@#()=-]*")

StateValue = str | int | bool | None | list[str]


@dataclass(frozen=True)
class WriteAction:
    """One change the router can be asked to make. Everything but the values of ``params`` is constant."""

    name: str  # for logs and errors, and unique: "leds.set"
    service: str | None  # what the router runs once the fields are saved; None only with a mode other than "apply"
    params: Mapping[str, str] = field(default_factory=dict)  # field -> the pattern its whole value must match
    fixed: Mapping[str, str] = field(default_factory=dict)  # field -> its constant value
    reads: tuple[str, ...] = ()  # the nvram keys the plan function may read with ``fresh.nvram``
    mode: str = "apply"
    disruptive: bool = False  # needs ASUSROUTER_ENABLE_DISRUPTIVE as well
    read_back: tuple[float, ...] = READ_BACK  # waits before each read-back; empty when there can be none

    def __post_init__(self) -> None:
        def require(ok: object, why: str) -> None:
            if not ok:
                raise ValueError(f"write action {self.name!r}: {why}")

        require(self.name.strip(), "it needs a name")
        require(_MODE.fullmatch(self.mode), "the mode is a plain word")
        require(self.service is None or _SERVICE.fullmatch(self.service), "the service is one or more plain words")
        require(self.service or self.mode != "apply", "an apply without a service would save a value nothing reads")
        require(self.service or self.fixed or self.params, "a mode with no service and no fields has no stated target")
        require(not set(self.params) & set(self.fixed), "a field is either fixed or a parameter")
        for name in (*self.params, *self.fixed, *self.reads):
            require(_FIELD.fullmatch(name), f"{name!r} is not a plain field name")
            require(name not in (_SERVICE_FIELD, _MODE_FIELD), f"{name!r} is set by the framework only")
            require(not SECRET_KEY.search(name), f"{name!r} matches the deny rule for secrets")
        for name, value in self.fixed.items():
            require(_VALUE.fullmatch(value), f"the constant for {name!r} has a character no value may have")
        for pattern in self.params.values():
            re.compile(pattern)
        require(all(s >= 0 for s in self.read_back), "a read-back wait is not negative")
        require(sum(self.read_back) <= MAX_READ_BACK, f"the read-back waits add up to more than {MAX_READ_BACK:g} s")
        # Frozen for real: a template must not be editable through the mappings it was given.
        object.__setattr__(self, "params", MappingProxyType(dict(self.params)))
        object.__setattr__(self, "fixed", MappingProxyType(dict(self.fixed)))


def _refuse(why: str) -> NotAllowed:
    return NotAllowed("the write endpoint", message=f"Refused a change to the router: {why}. Nothing was sent.")


class WriteAllowlist:
    """The actions the enabled write tools declared, and nothing else. Built only when writes are enabled."""

    def __init__(self, actions: Iterable[WriteAction] = (), *, disruptive: bool = False) -> None:
        by_name: dict[str, WriteAction] = {}
        for action in actions:
            if action.name in by_name:
                raise ValueError(f"two write actions are named {action.name!r}")
            if action.disruptive and not disruptive:
                raise ValueError(f"write action {action.name!r} needs ASUSROUTER_ENABLE_DISRUPTIVE")
            by_name[action.name] = action
        self.actions: Final[Mapping[str, WriteAction]] = MappingProxyType(by_name)
        self.state_keys: Final = frozenset(key for action in by_name.values() for key in action.reads)

    def fields(self, action: WriteAction, params: Mapping[str, str]) -> dict[str, str]:
        """The checked fields of one request, or ``NotAllowed``. Errors name the field, never its value."""
        if self.actions.get(action.name) is not action:
            raise _refuse(f"action {action.name[:40]!r} is not on the write allowlist")
        if set(params) != set(action.params):
            raise _refuse(
                f"action {action.name!r} takes exactly the fields {', '.join(sorted(action.params)) or 'none'}"
            )
        for name, pattern in action.params.items():
            value = params[name]
            if (
                not isinstance(value, str)
                or len(value) > MAX_VALUE
                or not _VALUE.fullmatch(value)
                or not re.fullmatch(pattern, value)
            ):
                raise _refuse(f"the value for {name!r} is not one action {action.name!r} may send")
        return {**action.fixed, **{name: params[name] for name in action.params}}

    def build(self, action: WriteAction, params: Mapping[str, str]) -> str:
        """The request body: one compact JSON object, as the asusrouter library 2.0.3 builds it.

        ASSUMPTION AR-018: the mode, then the service if there is one, then the fields, every value as text. ``_VALUE``
        has no quote or backslash although JSON could escape them: what the router does with one is not known.
        """
        body = {_MODE_FIELD: action.mode}
        if action.service is not None:
            body[_SERVICE_FIELD] = action.service
        return json.dumps({**body, **self.fields(action, params)}, separators=(",", ":"))

    def build_state_read(self, keys: Sequence[str]) -> str:
        """The hook query reading these nvram keys, each of which an enabled action declared in ``reads``."""
        if not keys:
            raise _refuse("there is no state to read")
        for key in keys:
            if key not in self.state_keys or SECRET_KEY.search(key):
                raise _refuse(f"nvram key {key[:40]!r} is not one an enabled action reads")
        return "hook=" + ";".join(f"nvram_get({key})" for key in keys)


class WriteAnswer(NamedTuple):
    """What the router said to a request that was sent (or may have been). The read-back decides what happened."""

    accepted: bool | None  # True: it named the service it runs. False: it said no. None: no answer, or no telling.
    needs_seconds: int | None  # the router's own estimate until the change is in effect


class WritingClient(RouterClient):
    """The router client with the write path. Built by ``make_writes`` only, so only when writes are enabled."""

    def __init__(self, config: Config, allowlist: WriteAllowlist, **kwargs: Any) -> None:
        super().__init__(config, **kwargs)
        self._writes = allowlist

    @staticmethod
    def _method(endpoint: str) -> str:
        return "POST" if endpoint == WRITE_ENDPOINT else RouterClient._method(endpoint)

    async def read_state(self, keys: Sequence[str]) -> str:
        """The body of a read of nvram keys the write allowlist names (the read allowlist does not have them)."""
        return await self._authenticated(HOOK, self._writes.build_state_read(keys))

    async def apply(self, action: WriteAction, params: Mapping[str, str]) -> WriteAnswer:
        """Send ``action`` once. Raises only when nothing was sent; from there on it answers, whatever happened."""
        payload = self._writes.build(action, params)
        self._gate()
        token = await self._session_token(stale=None)
        session = self._ensure_session()
        try:
            answer = await self._send(session, WRITE_ENDPOINT, payload, token)
        except _Transport as exc:
            self._failed(exc.error)
            if not exc.reached:
                raise exc.error from None
            return WriteAnswer(None, None)
        except ParseFailed:  # an answer too large to read
            return WriteAnswer(None, None)
        status = _error_status(answer.body)
        gone = (300 <= answer.status < 400 and "login" in answer.location.lower()) or _looks_like_login_page(
            answer.body
        )
        if gone or (status is not None and status[0] in _EXPIRED_STATUS):
            if self._token == token:
                self._token = None  # the read-back logs in again; the write itself is not repeated
            return WriteAnswer(False, None)
        if status is not None and status[0] not in _OK_STATUS:
            self._access_error(WRITE_ENDPOINT, status[0], status[1])  # applies the stop and lockout rules
            return WriteAnswer(False, None)
        obj = _json_object(answer.body) if answer.status == 200 else None
        if obj is None:
            return WriteAnswer(None, None)
        return WriteAnswer(_accepted(action.service, obj), _seconds(obj.get("restart_needed_time")))


def _accepted(service: str | None, answer: Mapping[str, Any]) -> bool | None:
    """What the router's answer says of ``service``: yes, no, or nothing. Never a guess at a no.

    ASSUMPTION AR-018: naming the service is a yes. Naming another, or no service and ``modify`` false, is a no: both
    versions of the asusrouter library read them so (1.21.4 and 2.0.3). They disagree on the rest, so it is neither. A
    mode without a service answers nothing they both read as a no.
    """
    if service is None:
        return None
    ran = answer.get("run_service")
    named = "" if ran is None else str(ran).strip().strip(";")
    if named:
        return named == service
    return False if str(answer.get("modify")).strip().lower() in ("0", "false") else None


def _seconds(value: Any) -> int | None:
    try:
        seconds = int(str(value).strip())
    except ValueError:
        return None
    return seconds if 0 <= seconds <= 3600 else None


# --- what a write tool is written with -----------------------------------------------------------------------------


class FreshReader:
    """What a plan function reads the router with: never the cache, never stale. Any failure is a ``RouterError``."""

    def __init__(self, data: RouterData, client: WritingClient) -> None:
        self._data = data
        self._client = client
        self.seen: dict[str, str] = {}  # every nvram value read, part of what a confirm token is bound to

    async def nvram(self, *keys: str) -> dict[str, str]:
        """These nvram keys' values, as the router sends them. A key missing from the answer is ``ParseFailed``."""
        answer = parse_hook(await self._client.read_state(keys))
        if any(not isinstance(answer.get(key), str) for key in keys):
            raise ParseFailed(HOOK, message="The router's answer lacks a setting this change depends on.")
        values = {key: str(answer[key]) for key in keys}
        self.seen.update(values)
        return values

    async def source(self, name: str) -> Any:
        """One of ``data.SOURCES``, parsed, for context such as a client's name. It is not part of the token's binding:
        put what matters in ``Plan.current``."""
        return await self._data.read_fresh(name)


class Change(NamedTuple):
    setting: str  # in plain words, or the router's own name for it
    before: StateValue
    after: StateValue


@dataclass(frozen=True)
class Plan:
    """What a plan function found. ``action`` is ``None`` when the state already is what the arguments ask for: that
    is how a needless write is avoided, and how the read-back knows the change took effect."""

    current: Mapping[str, StateValue]  # the state that matters, as shown to the caller; nothing that drifts by itself
    action: WriteAction | None = None
    params: Mapping[str, str] = field(default_factory=dict)
    changes: Sequence[Change] = ()
    effect: str = ""  # one or two sentences: what happens on the network, and what does not


PlanFn = Callable[[FreshReader], Awaitable[Plan]]

ConfirmToken = Annotated[
    str | None,
    Field(
        description="Omit it for a preview, which changes nothing. To make the previewed change, call again with the "
        "same arguments and the preview's confirm_token."
    ),
]


class WriteChange(TypedDict):
    setting: str
    before: StateValue
    after: StateValue


class WritePayload(Envelope):
    """The answer of every write tool."""

    # preview: nothing changed yet. no_change: already so, nothing to do. state_changed: refused, with a new preview.
    # applied: read back and confirmed. not_applied: sent, but the router still reports the old state.
    # unconfirmed: sent, and it could not be read back.
    status: Literal["preview", "no_change", "state_changed", "applied", "not_applied", "unconfirmed"]
    message: str
    current: dict[str, StateValue]  # the state as last read: before the change in a preview, after it once applied
    changes: list[WriteChange]
    effect: str | None
    request: dict[str, str]  # exactly what is sent, or was: the service the router runs and the fields it saves
    confirm_token: NotRequired[str]
    expires_in_seconds: NotRequired[int]
    router_needs_seconds: NotRequired[int]  # the router's own estimate until the change is in effect


class Writes:
    """Runs plans for the write tools: the preview, the confirmation, the one request, and the read-back."""

    def __init__(
        self,
        data: RouterData,
        client: WritingClient,
        allowlist: WriteAllowlist,
        confirmations: Confirmations,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.data = data
        self._client = client
        self._allowlist = allowlist
        self._confirmations = confirmations
        self._sleep = sleep
        self._lock = asyncio.Lock()

    async def run(
        self, config: Config, tool: str, args: Mapping[str, object], plan: PlanFn, confirm_token: str | None
    ) -> WritePayload:
        expected = None if confirm_token is None else self._confirmations.redeem(confirm_token, tool, args)
        async with self._lock:
            reader = FreshReader(self.data, self._client)
            found = await plan(reader)
            if found.action is None:
                log.info("Write %s: no_change", tool)
                return self._payload(config, "no_change", "Already so: there is nothing to change.", found)
            request = self._request(found)
            seen = digest(
                {
                    "nvram": reader.seen,
                    "current": dict(found.current),
                    "action": found.action.name,
                    "request": request,
                    "changes": [list(c) for c in found.changes],
                    "effect": found.effect,
                }
            )
            if expected is None or not hmac.compare_digest(expected, seen):
                status: Literal["preview", "state_changed"] = "preview" if expected is None else "state_changed"
                message = (
                    "Nothing has changed yet. To make this change, call again with the same arguments and this "
                    "confirm_token."
                    if expected is None
                    else "Not done: the router's state is not what the preview showed. Nothing was changed. This is a "
                    "new preview, with a new confirm_token."
                )
                payload = self._payload(config, status, message, found, request)
                payload["confirm_token"] = self._confirmations.issue(tool, args, seen)
                payload["expires_in_seconds"] = int(TOKEN_TTL)
                log.info("Write %s: %s", tool, status)
                return payload
            return await self._apply(config, tool, plan, found, found.action, request)

    async def _apply(
        self, config: Config, tool: str, plan: PlanFn, found: Plan, action: WriteAction, request: dict[str, str]
    ) -> WritePayload:
        log.info("Write %s: sending %s", tool, action.name)
        try:
            answer = await self._client.apply(action, found.params)
        except RouterError:
            raise  # nothing was sent
        except Exception as err:  # it may have been: say so, rather than fail as if it was not
            log.error("Write %s: no usable answer: %s", tool, type(err).__name__)
            answer = WriteAnswer(None, None)
        finally:
            self.data.expire()  # even if this call is cancelled half way
        after = await self._read_back(tool, plan, action)
        status: Literal["applied", "not_applied", "unconfirmed"]
        if after is None:
            status = "unconfirmed"
            message = (
                "Sent. What it did cannot be read back by this call: check with asusrouter_get_status in a few "
                "minutes, and do not repeat it blindly."
                if not action.read_back
                else "The change was sent, but its effect could not be read back. Do not assume either way, and do not "
                "repeat it blindly: call again without confirm_token to see the state."
            )
        elif after.action is None:
            status, message = "applied", "Done: the router reports the new state."
        else:
            status = "not_applied"
            message = (
                "The router refused the change, and still reports the old state."
                if answer.accepted is False
                else "The change was sent, but the router still reports the old state. It may need longer: call again "
                "without confirm_token to see the state."
            )
        log.info("Write %s: %s (accepted: %s)", tool, status, answer.accepted)
        shown = Plan(after.current if after else found.current, action, found.params, found.changes, found.effect)
        payload = self._payload(config, status, message, shown, request)
        if answer.needs_seconds is not None:
            payload["router_needs_seconds"] = answer.needs_seconds
        return payload

    async def _read_back(self, tool: str, plan: PlanFn, action: WriteAction) -> Plan | None:
        """The last plan that could be made after the change, stopping at the first with nothing left to change.
        ``None`` when none could. ASSUMPTION AR-019: a setting that was taken reads back from the same place."""
        after: Plan | None = None
        for wait in action.read_back:
            await self._sleep(wait)
            try:
                after = await plan(FreshReader(self.data, self._client))
            except RouterError as err:
                log.info("Write %s: read-back failed: %s", tool, err.code)
            except Exception as err:  # the change was sent: say so, rather than fail as if it was not
                log.error("Write %s: read-back failed: %s", tool, type(err).__name__)
            else:
                if after.action is None:
                    break
        return after

    def _request(self, found: Plan) -> dict[str, str]:
        """What will be sent, checked now, so that a preview never offers what the allowlist would refuse."""
        assert found.action is not None
        if not found.changes or not found.effect.strip():
            raise ValueError(f"the plan for {found.action.name!r} does not say what changes, or to what effect")
        if any(SECRET_KEY.search(change.setting) for change in found.changes):
            raise _refuse("it names a setting the deny rule for secrets matches")
        fields = self._allowlist.fields(found.action, found.params)
        return fields if found.action.service is None else {"service": found.action.service, **fields}

    @staticmethod
    def _payload(
        config: Config,
        status: Literal["preview", "no_change", "state_changed", "applied", "not_applied", "unconfirmed"],
        message: str,
        found: Plan,
        request: dict[str, str] | None = None,
    ) -> WritePayload:
        fresh = envelope(config, Freshness(False, 0.0, None))  # every answer comes from a read made for it
        return {
            "system": fresh["system"],
            "generated_at": fresh["generated_at"],
            "stale": False,
            "status": status,
            "message": message,
            "current": strip_secrets(dict(found.current)),
            "changes": [{"setting": c.setting, "before": c.before, "after": c.after} for c in found.changes],
            "effect": found.effect or None,
            "request": request or {},
        }


def make_writes(
    config: Config,
    actions: Iterable[WriteAction],
    *,
    client_options: Mapping[str, Any] | None = None,
    cache: TtlCache | None = None,
    confirmations: Confirmations | None = None,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> Writes:
    """The write path for ``config``: its allowlist, its client, and the data the read tools share with it. Refuses to
    exist without the flag. The keyword arguments are for tests (a fake clock and sleep)."""
    if not config.enable_writes:
        raise WritesDisabled()
    allowlist = WriteAllowlist(actions, disruptive=config.enable_disruptive)
    client = WritingClient(config, allowlist, **(client_options or {}))
    data = RouterData(client, cache or TtlCache())
    return Writes(data, client, allowlist, confirmations or Confirmations(), sleep)


async def run_write(
    ctx: AppContext, *, tool: str, args: Mapping[str, object], plan: PlanFn, confirm_token: str | None
) -> WritePayload:
    """The body of every write tool. ``args`` are all its arguments but the token, in the form the plan acts on."""
    try:
        require_data(ctx)
        if ctx.writes is None:
            raise WritesDisabled()
        return await ctx.writes.run(ctx.config, tool, args, plan, confirm_token)
    except RouterError as err:
        raise tool_error(err) from None
