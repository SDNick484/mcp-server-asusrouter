"""The read tools, one module each. ``server.build_server`` calls each module's ``register(mcp, ctx)`` in this order:
status, clients, topology, wan, wifi, firmware. Shared pieces are in ``common.py``."""

from . import clients, firmware, status, topology, wan, wifi

MODULES = (status, clients, topology, wan, wifi, firmware)

__all__ = ["MODULES", "clients", "firmware", "status", "topology", "wan", "wifi"]
