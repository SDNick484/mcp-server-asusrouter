"""A fake router for tests and the ``sim`` command, serving the sanitised fixture sets. It binds 127.0.0.1 only.

``PROFILES`` are the fixture sets under ``fixtures/``: ``healthy`` (the AiMesh node online), ``stale_node`` (the node
stuck offline while its link is up), and ``hook_fallback`` (``healthy`` on firmware whose client page is a stub, with
the clients in the ``get_clientlist`` hook: synthetic, never captured, ASSUMPTION AR-016). Kept here, apart from
``fake_router``, so the command line can list them without importing the web server.
"""

PROFILES = ("healthy", "stale_node", "hook_fallback")
