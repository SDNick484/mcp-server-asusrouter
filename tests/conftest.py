"""Shared fixtures. Nothing here talks to a router."""

from __future__ import annotations

import os

import pytest


# Async tests use anyio's pytest plugin (marked with pytest.mark.anyio) rather than pytest-asyncio: it runs an
# async fixture's setup and teardown in the same task, which the MCP SDK's in-process Client (built on anyio)
# requires.
@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """No ASUSROUTER_* or MCP_* variables from the developer's shell leak into a test."""
    for name in list(os.environ):
        if name.startswith(("ASUSROUTER_", "MCP_", "CF_ACCESS_")):
            monkeypatch.delenv(name)
    return monkeypatch
