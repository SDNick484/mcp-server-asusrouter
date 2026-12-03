"""Rules the code base keeps by construction. Each scans the source, so a slip fails here, not in review.

- The ``asusrouter`` library is imported in ``parse.py`` and nowhere else.
- No code in ``src/`` names a write or diagnostic endpoint. v1 has no write path at all.
- No code in ``src/`` names the actions that have no code path at any version: firmware flash, factory reset,
  AiMesh rebuild or node removal, admin credential change.
- Tracked files carry placeholders only: no real LAN address or LAN domain.
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "asusrouter_mcp"

WRITE_ENDPOINTS = r"apply\.cgi|applyapp\.cgi|netool\.cgi|set_ledg\.cgi|get_diag_"
# Never at any version: firmware flash, factory reset, AiMesh rebuild or node removal, admin credential change.
NEVER_ACTIONS = (
    r"rc_service|restore_?default|factory_?reset|reset_?to_?default|upgrade\.cgi|start_?upgrade|firmware_?flash"
    r"|flash_?firmware|rebuild_?aimesh|aimesh_?rebuild|remove_?node|amas_?remove|amas_?rebuild"
    r"|change_?password"  # (the nvram credential keys are kept out by allowlist.SECRET_KEY instead)
)


def _is_library(module: str | None) -> bool:
    """True for the ``asusrouter`` library (and its submodules), not for ``asusrouter_mcp``."""
    return module is not None and (module == "asusrouter" or module.startswith("asusrouter."))


def offenders_importing(root: Path, allow: set[str]) -> list[str]:
    """Files under ``root`` (not named in ``allow``) that import the asusrouter library, by any spelling."""
    found = []
    for path in sorted(root.rglob("*.py")):
        if path.name in allow:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str | None] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module]
            elif isinstance(node, ast.Call) and node.args:
                fn = node.func
                called = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
                first = node.args[0]
                if called in ("import_module", "__import__") and isinstance(first, ast.Constant):
                    names = [first.value if isinstance(first.value, str) else None]
            if any(_is_library(n) for n in names):
                found.append(str(path.relative_to(root)))
                break
    return found


def grep_src(pattern: str, root: Path = SRC) -> list[str]:
    """``path:line`` of every line under ``root`` that matches ``pattern``."""
    rx = re.compile(pattern)
    hits = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix in {".py", ".json", ".sh", ".txt", ".md", ""}:
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{path.relative_to(root)}:{number}")
    return hits


def test_only_parse_imports_asusrouter():
    assert offenders_importing(SRC, allow={"parse.py"}) == []


def test_the_import_scan_catches_every_spelling(tmp_path):
    spellings = {
        "a.py": "import asusrouter",
        "b.py": "from asusrouter import AsusRouter",
        "c.py": "from asusrouter.modules.endpoint import read",
        "d.py": "import asusrouter.tools.security as s",
        "e.py": "import importlib\nimportlib.import_module('asusrouter.modules')",
        "f.py": "__import__('asusrouter')",
        "g.py": "def late():\n    from asusrouter import x\n",
    }
    innocent = {
        "ok1.py": "import asusrouter_mcp",
        "ok2.py": "from asusrouter_mcp.config import Config",
        "ok3.py": "from . import asusrouter",
        "ok4.py": "# import asusrouter\nname = 'asusrouter'",
    }
    for name, body in {**spellings, **innocent}.items():
        (tmp_path / name).write_text(body)
    (tmp_path / "parse.py").write_text("import asusrouter")  # the one allowed importer
    assert offenders_importing(tmp_path, allow={"parse.py"}) == sorted(spellings)


def test_no_write_endpoint_named_in_src():
    assert grep_src(WRITE_ENDPOINTS) == []


def test_the_write_scan_would_catch_one(tmp_path):
    for i, name in enumerate(("apply.cgi", "applyapp.cgi", "netool.cgi", "set_ledg.cgi", "get_diag_ping")):
        (tmp_path / f"m{i}.py").write_text(f'URL = "/{name}"\n')
    assert len(grep_src(WRITE_ENDPOINTS, tmp_path)) == 5


def test_no_never_action_named_in_src():
    assert grep_src(NEVER_ACTIONS) == []


def test_the_never_scan_would_catch_one(tmp_path):
    for i, text in enumerate(("rc_service=restart_wireless", "restore_default", "factory_reset", "start_upgrade")):
        (tmp_path / f"m{i}.py").write_text(text + "\n")
    assert len(grep_src(NEVER_ACTIONS, tmp_path)) == 4


def test_the_allowlist_has_no_write_endpoint():
    from asusrouter_mcp.allowlist import READ_ENDPOINTS

    assert not [e for e in READ_ENDPOINTS if re.search(WRITE_ENDPOINTS, e)]


def _tracked_files() -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True, text=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [ROOT / p for p in out.split("\0") if p and (ROOT / p).is_file()]


# These files state the rule itself (they say what to grep for), so they name the pattern they forbid.
RULE_STATING_FILES = {"CLAUDE.md", "CONTRIBUTING.md"}


def test_tracked_files_carry_no_real_lan_address():
    # Placeholders only: 192.0.2.x, router.example.com, node-1, AA:BB:CC:00:00:01. The pattern is assembled
    # here so this file does not trip its own check.
    lan = re.compile("192" + r"\.168\.")
    hits = []
    for path in _tracked_files():
        relative = path.relative_to(ROOT)
        if (
            path.suffix in {".png", ".jpg", ".whl", ".gz"}
            or relative.parts[0] == "docs"
            or relative.name in RULE_STATING_FILES
        ):
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if lan.search(text):
            hits.append(str(path.relative_to(ROOT)))
    assert hits == []
