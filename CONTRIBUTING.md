# Contributing

The most useful contribution right now is a **hardware report**: run
[HARDWARE_VALIDATION.md](HARDWARE_VALIDATION.md) (or just try the tools) against your ASUS router and
[tell us what happened](https://github.com/SDNick484/mcp-server-asusrouter/issues/new).
Much of what the server assumes about ASUSWRT and AiMesh has only run against fixtures and one pair of devices.

## Working on the code

```sh
git clone https://github.com/SDNick484/mcp-server-asusrouter.git && cd mcp-server-asusrouter
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ruff check . && ruff format --check . && mypy src && pytest && python scripts/sync_shared.py --check
```

That line is the gate: CI runs the same checks. Tests never contact a router; the only live contact is the
owner's hardware pass.

The rules the code follows (read-only by default, writes only as named and previewed actions, a request allowlist, the
`asusrouter` library imported in one file, no secrets anywhere, placeholders only in tracked files, ...) are in
[CLAUDE.md](CLAUDE.md).
`remote.py`, `logsafe.py`, `tasks.py`, `ratelimit.py`, `registry.py`, `lookup.py`, `tools.py`, `feedback.py`, and their
tests are shared with sibling servers and come from
[mcp-server-shared](https://github.com/SDNick484/mcp-server-shared); change them there, then run
`python scripts/sync_shared.py --update` here. The package carries its own copies, so it does not
depend on mcp-server-shared at runtime.

Use placeholders in everything you commit or paste into an issue: `192.0.2.1`, `router.example.com`, `node-1`,
`AA:BB:CC:00:00:01`, and `203.0.113.x` for a WAN address. Before committing, check the staged diff for real
addresses: `git diff --cached | grep -nE '192\.168\.'` must print nothing.

## Releasing

1. Bump `__version__` in `src/asusrouter_mcp/__init__.py` (`pyproject.toml` reads it from there) and
   add a `## [x.y.z] - YYYY-MM-DD` section to [CHANGELOG.md](CHANGELOG.md). Merge that to `main`.
2. Tag the merge commit (the one whose `__version__` matches the tag) and push the tag:

   ```sh
   git checkout main && git pull
   git tag -a v0.1.0 -m v0.1.0 && git push origin v0.1.0
   ```

3. `.github/workflows/release.yml` checks the tag against the version and the changelog, builds,
   checks the wheel installs and runs on its own, publishes to PyPI and creates the GitHub release
   with the changelog section as its notes.

### One-time setup for PyPI (trusted publishing, no token)

1. Make a [PyPI](https://pypi.org/account/register/) account with two-factor authentication.
2. Account, then Publishing, then **Add a new pending publisher** (GitHub): project
   `mcp-server-asusrouter`, owner `SDNick484`, repository `mcp-server-asusrouter`, workflow
   `release.yml`, environment `pypi`. "Pending" means the project is created by its first upload.
3. In the GitHub repo: Settings, then Environments, then **New environment** `pypi`. Optionally add
   yourself as a required reviewer, so every publish waits for your click.

To rehearse first, do the same on [TestPyPI](https://test.pypi.org) and point a copy of the
publish step at it with `repository-url: https://test.pypi.org/legacy/`.
