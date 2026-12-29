"""The per-key TTL cache: single-flight, stale fallback on router errors, and nothing else swallowed."""

from __future__ import annotations

import asyncio

import pytest

from asusrouter_mcp.cache import Freshness, TtlCache, combine
from asusrouter_mcp.errors import Unreachable

pytestmark = pytest.mark.anyio


class Counter:
    """A fetch function that counts its calls and returns the count (or raises what it is told to)."""

    def __init__(self, gate: asyncio.Event | None = None) -> None:
        self.calls = 0
        self.gate = gate
        self.raise_next: BaseException | None = None

    async def __call__(self) -> int:
        self.calls += 1
        if self.gate is not None:
            await self.gate.wait()
        await asyncio.sleep(0)
        if self.raise_next is not None:
            raise self.raise_next
        return self.calls


async def test_cache_single_flight(clock):
    cache = TtlCache(clock=clock)
    gate = asyncio.Event()
    fetch = Counter(gate)
    callers = [asyncio.ensure_future(cache.get("clients", 30, fetch)) for _ in range(5)]
    await asyncio.sleep(0)
    gate.set()
    results = await asyncio.gather(*callers)
    assert fetch.calls == 1
    assert results == [(1, Freshness(stale=False, age_seconds=0.0, stale_reason=None))] * 5


async def test_a_value_is_served_from_the_cache_within_its_ttl(clock):
    cache = TtlCache(clock=clock)
    fetch = Counter()
    await cache.get("k", 30, fetch)
    clock.advance(10)
    assert await cache.get("k", 30, fetch) == (1, Freshness(False, 10.0, None))
    assert fetch.calls == 1


async def test_a_value_is_fetched_again_once_its_ttl_has_passed(clock):
    cache = TtlCache(clock=clock)
    fetch = Counter()
    await cache.get("k", 30, fetch)
    clock.advance(30)
    assert await cache.get("k", 30, fetch) == (2, Freshness(False, 0.0, None))


async def test_the_ttl_belongs_to_the_call_not_the_key(clock):
    """One source shared by groups with different TTLs: each caller judges the age by its own TTL."""
    cache = TtlCache(clock=clock)
    fetch = Counter()
    await cache.get("onboarding", 30, fetch)
    clock.advance(45)
    assert (await cache.get("onboarding", 60, fetch))[0] == 1  # topology: 45 s old is fine
    assert (await cache.get("onboarding", 30, fetch))[0] == 2  # clients: too old, fetched again


async def test_cache_serves_stale_on_router_error(clock):
    cache = TtlCache(clock=clock)
    fetch = Counter()
    await cache.get("clients", 30, fetch)
    clock.advance(31)
    fetch.raise_next = Unreachable()
    value, fresh = await cache.get("clients", 30, fetch)
    assert (value, fresh) == (1, Freshness(stale=True, age_seconds=31.0, stale_reason="unreachable"))


async def test_a_success_after_a_failure_is_fresh_again(clock):
    cache = TtlCache(clock=clock)
    fetch = Counter()
    await cache.get("k", 30, fetch)
    clock.advance(31)
    fetch.raise_next = Unreachable()
    assert (await cache.get("k", 30, fetch))[1].stale
    fetch.raise_next = None
    assert await cache.get("k", 30, fetch) == (3, Freshness(False, 0.0, None))


async def test_cache_raises_without_previous_value(clock):
    cache = TtlCache(clock=clock)
    fetch = Counter()
    fetch.raise_next = Unreachable()
    with pytest.raises(Unreachable):
        await cache.get("k", 30, fetch)


async def test_a_bug_is_never_hidden_behind_stale_data(clock):
    """Only RouterError falls back to the last value: anything else is a bug and propagates."""
    cache = TtlCache(clock=clock)
    fetch = Counter()
    await cache.get("k", 30, fetch)
    clock.advance(31)
    fetch.raise_next = KeyError("shape")
    with pytest.raises(KeyError):
        await cache.get("k", 30, fetch)


async def test_concurrent_callers_share_one_failure(clock):
    cache = TtlCache(clock=clock)
    gate = asyncio.Event()
    fetch = Counter(gate)
    fetch.raise_next = Unreachable()
    callers = [asyncio.ensure_future(cache.get("k", 30, fetch)) for _ in range(4)]
    await asyncio.sleep(0)
    gate.set()
    results = await asyncio.gather(*callers, return_exceptions=True)
    assert fetch.calls == 1
    assert all(isinstance(r, Unreachable) for r in results)


async def test_a_cancelled_caller_does_not_cancel_the_shared_fetch(clock):
    cache = TtlCache(clock=clock)
    gate = asyncio.Event()
    fetch = Counter(gate)
    first = asyncio.ensure_future(cache.get("k", 30, fetch))
    second = asyncio.ensure_future(cache.get("k", 30, fetch))
    await asyncio.sleep(0)
    first.cancel()
    gate.set()
    assert (await second)[0] == 1
    assert first.cancelled()
    assert fetch.calls == 1


async def test_keys_are_independent(clock):
    cache = TtlCache(clock=clock)
    a, b = Counter(), Counter()
    await cache.get("a", 30, a)
    await cache.get("b", 30, b)
    assert (a.calls, b.calls) == (1, 1)


def test_combine_is_stale_when_any_part_is():
    fresh = Freshness(False, 5.0, None)
    stale = Freshness(True, 40.0, "backing_off")
    assert combine([fresh, stale, Freshness(True, 10.0, "unreachable")]) == Freshness(True, 40.0, "backing_off")
    assert combine([fresh, Freshness(False, 12.0, None)]) == Freshness(False, 12.0, None)
    assert combine([]) == Freshness(False, 0.0, None)


# --- expire: a write changed the router ---------------------------------------------------------------------------


async def test_expire_makes_the_next_get_fetch_however_fresh_the_value(clock):
    cache, fetch = TtlCache(clock=clock), Counter()
    assert await cache.get("wan", 30, fetch) == (1, Freshness(False, 0.0, None))
    cache.expire()
    assert (await cache.get("wan", 30, fetch))[0] == 2
    assert (await cache.get("wan", 30, fetch))[0] == 2  # and that one is cached again


async def test_an_expired_value_is_still_the_stale_fallback(clock):
    cache, fetch = TtlCache(clock=clock), Counter()
    await cache.get("wan", 30, fetch)
    cache.expire()
    clock.advance(5)
    fetch.raise_next = Unreachable()
    assert await cache.get("wan", 30, fetch) == (1, Freshness(True, 5.0, "unreachable"))


async def test_a_fetch_running_at_the_expiry_is_not_joined_and_never_overwrites_a_newer_value(clock):
    cache = TtlCache(clock=clock)
    gate = asyncio.Event()
    before = asyncio.ensure_future(cache.get("wan", 30, lambda: _held(gate, "before the write")))
    await asyncio.sleep(0)
    await asyncio.sleep(0)  # the call has started its fetch, and the fetch is waiting for the router
    cache.expire()
    fetch = Counter()
    assert (await cache.get("wan", 30, fetch))[0] == 1
    gate.set()
    await before
    assert (await cache.get("wan", 30, fetch))[0] == 1 and fetch.calls == 1


async def test_a_fetch_running_at_the_expiry_is_stored_as_expired(clock):
    cache = TtlCache(clock=clock)
    gate = asyncio.Event()
    before = asyncio.ensure_future(cache.get("wan", 30, lambda: _held(gate, "before the write")))
    await asyncio.sleep(0)
    await asyncio.sleep(0)  # the call has started its fetch, and the fetch is waiting for the router
    cache.expire()
    gate.set()
    await before
    assert (await cache.get("wan", 30, Counter()))[0] == 1


async def _held(gate: asyncio.Event, value: str) -> str:
    await gate.wait()
    return value
