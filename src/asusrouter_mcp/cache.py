"""A small TTL cache between the router client and the read tools: single-flight, with a stale fallback.

- **Single-flight per key.** Calls that find a key missing or too old while a fetch for it is already running wait
  for that fetch instead of starting their own, so five tools asking at once cost the router one request. The fetch
  runs as its own task: a caller that gives up (a cancelled tool call) does not cancel it for the others.
- **The TTL belongs to the call.** ``get(key, ttl, fetch)`` judges the stored value's age against the caller's
  ``ttl``, so one source shared by groups with different TTLs (spec section 5.4) is fetched once and reused by
  every group that still finds it fresh enough.
- **Stale fallback.** When the fetch raises a ``RouterError`` (unreachable, backing off, locked out, ...) and an
  earlier value exists, that value is returned with ``Freshness(stale=True, stale_reason=<the error's code>)``,
  however old it is: ``age_seconds`` says how old. With no earlier value the error propagates. Anything other
  than a ``RouterError`` is a bug and always propagates.
- **Expiry.** ``expire`` makes every stored value too old for any TTL (a write changed the router), while keeping it
  for the stale fallback. A fetch that was running at that moment may carry the state from before: nobody new joins
  it, and what it brings is stored as already expired, and never over a newer value.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, replace
from typing import Any, TypeVar, cast

from .errors import RouterError

T = TypeVar("T")


@dataclass(frozen=True)
class Freshness:
    """How fresh an answer is. ``age_seconds`` is the time since the value was fetched, on the cache's clock."""

    stale: bool
    age_seconds: float
    stale_reason: str | None  # the RouterError code that made it stale


def combine(parts: Iterable[Freshness]) -> Freshness:
    """One ``Freshness`` for an answer built from several cached values: stale if any part is (with the first
    stale part's reason), as old as the oldest part."""
    items = list(parts)
    if not items:
        return Freshness(False, 0.0, None)
    stale = [p for p in items if p.stale]
    return Freshness(bool(stale), max(p.age_seconds for p in items), stale[0].stale_reason if stale else None)


@dataclass(frozen=True)
class _Entry:
    value: Any
    stored_at: float
    expired: bool = False


class TtlCache:
    """Values by key, each with the time it was fetched. See the module docstring for the rules."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._entries: dict[str, _Entry] = {}
        self._inflight: dict[str, asyncio.Task[Any]] = {}
        self._generation = 0  # counts the calls to expire

    def expire(self) -> None:
        """Every value stored so far, or being fetched now, is out of date: the next ``get`` fetches again."""
        self._generation += 1
        self._entries = {key: replace(entry, expired=True) for key, entry in self._entries.items()}
        self._inflight = {}

    async def get(self, key: str, ttl: float, fetch: Callable[[], Awaitable[T]]) -> tuple[T, Freshness]:
        """The value for ``key`` and how fresh it is, fetching it with ``fetch`` when missing or older than ``ttl``."""
        entry = self._entries.get(key)
        if entry is not None and not entry.expired and self._clock() - entry.stored_at < ttl:
            return cast(T, entry.value), Freshness(False, self._clock() - entry.stored_at, None)

        task = self._inflight.get(key)
        if task is None:
            task = asyncio.get_running_loop().create_task(self._fetch(key, fetch))
            self._inflight[key] = task
            task.add_done_callback(lambda done: self._finished(key, done))
        try:
            await asyncio.shield(task)
        except RouterError as err:
            entry = self._entries.get(key)
            if entry is None:
                raise
            return cast(T, entry.value), Freshness(True, self._clock() - entry.stored_at, err.code)
        entry = self._entries[key]
        return cast(T, entry.value), Freshness(False, self._clock() - entry.stored_at, None)

    async def _fetch(self, key: str, fetch: Callable[[], Awaitable[T]]) -> None:
        generation = self._generation
        value = await fetch()
        outdated = generation != self._generation
        newer = self._entries.get(key)
        if outdated and newer is not None and not newer.expired:
            return
        self._entries[key] = _Entry(value, self._clock(), expired=outdated)

    def _finished(self, key: str, task: asyncio.Task[Any]) -> None:
        if self._inflight.get(key) is task:
            del self._inflight[key]
        if not task.cancelled():
            task.exception()  # retrieved here, so a fetch every caller gave up on is not reported as never retrieved
