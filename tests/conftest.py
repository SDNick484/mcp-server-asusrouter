"""Shared fixtures. Nothing here talks to a router."""

from __future__ import annotations

import os
import ssl
from dataclasses import dataclass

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


# --- a fake clock, the fake router, and a throwaway TLS certificate --------------------------------------------
# Every socket in these fixtures is on 127.0.0.1. Nothing here ever reaches a real router or the LAN.

SIM_USER = "admin"
SIM_PASSWORD = "sim-password"


class FakeClock:
    """A monotonic clock that only moves when told to. ``sleep`` advances it instead of waiting."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def router_config(port: int, *, pin: str | None = None, password: str = SIM_PASSWORD, **overrides: object):
    """A Config aimed at a fake router on 127.0.0.1: plain HTTP unless a pin is given."""
    from asusrouter_mcp.config import Config

    values: dict[str, object] = {
        "host": "127.0.0.1",
        "username": SIM_USER,
        "password": password,
        "tls_sha256": pin,
        "port": port,
        "allow_insecure_http": pin is None,
    }
    values.update(overrides)
    return Config(**values)  # type: ignore[arg-type]


@pytest.fixture
async def fake():
    """A fake router on 127.0.0.1 over plain HTTP, with the test credentials."""
    from asusrouter_mcp.sim.fake_router import FakeRouter

    router = FakeRouter(username=SIM_USER, password=SIM_PASSWORD)
    await router.start()
    yield router
    await router.stop()


@pytest.fixture
async def client(fake, clock):
    """A RouterClient aimed at ``fake``, on the fake clock. Closed afterwards."""
    from asusrouter_mcp.client import RouterClient

    c = RouterClient(router_config(fake.port), clock=clock, sleep=clock.sleep)
    yield c
    await c.close()


@pytest.fixture
def closed_port() -> int:
    """A port on 127.0.0.1 that nothing listens on (bound, then released)."""
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@dataclass(frozen=True)
class TlsMaterial:
    certfile: str
    keyfile: str
    sha256: str  # lowercase hex of the leaf certificate's DER

    def server_context(self) -> ssl.SSLContext:
        ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
        ctx.load_cert_chain(self.certfile, self.keyfile)
        return ctx


@pytest.fixture(scope="session")
def tls_material(tmp_path_factory) -> TlsMaterial:
    """A self-signed certificate made at test time, so no key is ever committed."""
    import datetime
    import hashlib
    import ipaddress

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "router.example.com")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=30))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
        .sign(key, hashes.SHA256())
    )
    folder = tmp_path_factory.mktemp("tls")
    certfile, keyfile = folder / "cert.pem", folder / "key.pem"
    certfile.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    keyfile.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    keyfile.chmod(0o600)
    sha256 = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
    return TlsMaterial(str(certfile), str(keyfile), sha256)


@pytest.fixture
async def tls_server(tls_material):
    """The fake router over HTTPS with the throwaway certificate. ``tls_server.sha256`` is its pin."""
    from asusrouter_mcp.sim.fake_router import FakeRouter

    router = FakeRouter(username=SIM_USER, password=SIM_PASSWORD)
    await router.start(ssl_context=tls_material.server_context())
    router.sha256 = tls_material.sha256  # type: ignore[attr-defined]
    yield router
    await router.stop()


@pytest.fixture
async def sim_router(clock):
    """A factory: ``await sim_router("stale_node", sources={...})`` starts a fake router serving that fixture
    profile and returns a ``SimRouter`` (``.router``, ``.data``). Everything started is stopped afterwards."""
    from .simdata import start_sim_router

    started = []

    async def start(profile: str = "healthy", **kwargs):
        sim = await start_sim_router(profile, clock, **kwargs)
        started.append(sim)
        return sim

    yield start
    for sim in started:
        await sim.close()


@pytest.fixture
async def healthy(sim_router):
    """``RouterData`` reading the ``healthy`` fixture set from the fake router."""
    return (await sim_router("healthy")).data


@pytest.fixture
async def stale(sim_router):
    """``RouterData`` reading the ``stale_node`` fixture set (the AiMesh node stuck offline) from the fake router."""
    return (await sim_router("stale_node")).data


@pytest.fixture
async def write_rig(clock):
    """A factory: ``await write_rig(nvram={...})`` runs the server with writes enabled against a fake router that can
    be written to, and returns a ``WriteRig`` (``tests/writedata.py``)."""
    from contextlib import AsyncExitStack

    from .writedata import start_write_rig

    async with AsyncExitStack() as stack:

        async def start(**kwargs):
            return await start_write_rig(stack, clock, **kwargs)

        yield start


@pytest.fixture
def probe(monkeypatch):
    """The tests' own write tools (``tests/writeprobe.py``) in place of the package's."""
    from asusrouter_mcp import write_tools

    from . import writeprobe

    monkeypatch.setattr(write_tools, "load", lambda: [writeprobe, writeprobe.JOLT_MODULE])
    return writeprobe


@pytest.fixture
async def tls_server_http_only():
    """The fake router over plain HTTP only, to show an HTTPS config never falls back to it."""
    from asusrouter_mcp.sim.fake_router import FakeRouter

    router = FakeRouter(username=SIM_USER, password=SIM_PASSWORD)
    await router.start()
    yield router
    await router.stop()
