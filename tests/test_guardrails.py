"""Rules the code base keeps by construction. Each scans the source, so a slip fails here, not in review.

- The ``asusrouter`` library is imported in ``parse.py`` and nowhere else.
- Only ``writes.py`` names a write endpoint, and only the one it uses. No code in ``src/`` names a diagnostic one.
- Only ``writes.py`` names the request fields that select what the router runs.
- No code in ``src/``, ``writes.py`` included, names the actions that have no code path at any version: firmware flash,
  factory reset, AiMesh rebuild or node removal, admin credential change.
- Only ``context.py`` and the write tools import ``writes.py``, and nothing imports it at module level but those tools.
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

WRITE_ENDPOINTS = (
    r"apply\.cgi|applyapp\.cgi|netool\.cgi|set_ledg\.cgi|get_diag_"
    # The other endpoints the asusrouter library writes to or runs something with (AREndpoint, 2.0.3).
    r"|start_apply\.htm|chpass\.cgi|clean_ddns\.cgi|unreg_ASUSDDNS\.cgi|dns_ping\.cgi|ookla_speedtest"
)
# The request fields that say what the router runs. A write tool sets them through WriteAction, never by name.
WRITE_FIELDS = r"rc_service|action_mode"
# Never at any version: firmware flash, factory reset, AiMesh rebuild or node removal, admin credential change.
NEVER_ACTIONS = (
    r"restore_?default|factory_?reset|reset_?to_?default|upgrade\.cgi|start_?upgrade|firmware_?flash"
    r"|flash_?firmware|rebuild_?aimesh|aimesh_?rebuild|remove_?node|amas_?remove|amas_?rebuild"
    r"|change_?password"  # (the nvram credential keys are kept out by allowlist.SECRET_KEY instead)
    # The names the asusrouter library has for them (LIBRARY_NEVER below, and what the installed version adds).
    r"|reset_default|firmware_?upgrade|upgrade_?firmware|(re)?start_(webs_)?upgrade|stop_upgrade|re_reconnect|chpass|ob_selection"
)
# The values asusrouter 1.21.4 has for those actions (asusrouter.modules.system.AsusSystem, gone in 2.0). Written out,
# because the installed version no longer names all of them: a router still knows them.
LIBRARY_NEVER = (
    "ob_selection",
    "re_reconnect",
    "firmware_upgrade",
    "restart_upgrade",
    "start_upgrade",
    "stop_upgrade",
    "start_webs_upgrade",
    "restart_chpass",
    "reset_default",  # not in 1.21.4: 2.0.3 lists it in a comment as the AiMesh one (modules/common/command.py)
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


def files_of(hits: list[str]) -> set[str]:
    return {hit.rsplit(":", 1)[0] for hit in hits}


def test_only_writes_names_a_write_endpoint():
    assert files_of(grep_src(WRITE_ENDPOINTS)) == {"writes.py"}  # the path under src: not any other writes.py


def test_writes_names_only_the_endpoint_it_uses():
    named = set(re.findall(WRITE_ENDPOINTS, (SRC / "writes.py").read_text(encoding="utf-8")))
    assert named == {"applyapp.cgi"}


def test_only_writes_names_the_fields_that_select_what_runs():
    assert files_of(grep_src(WRITE_FIELDS)) == {"writes.py"}


def importers_of_writes(root: Path) -> dict[str, bool]:
    """Files under ``root`` that import ``writes`` or ``confirm``, and whether any does so when it is itself
    imported (not inside a function, and not under ``if TYPE_CHECKING``)."""
    found: dict[str, bool] = {}

    def visit(node: ast.AST, name: str, at_import: bool) -> None:
        for child in ast.iter_child_nodes(node):
            modules: list[str] = []
            if isinstance(child, ast.ImportFrom):
                modules = [child.module or "", *(alias.name for alias in child.names)]
            elif isinstance(child, ast.Import):
                modules = [alias.name for alias in child.names]
            if any(m.split(".")[-1] in ("writes", "confirm") for m in modules):
                found[name] = found.get(name, False) or at_import
            lazy = isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) or (
                isinstance(child, ast.If) and ast.unparse(child.test) == "TYPE_CHECKING"
            )
            visit(child, name, at_import and not lazy)

    for path in sorted(root.rglob("*.py")):
        visit(ast.parse(path.read_text(encoding="utf-8")), path.relative_to(root).as_posix(), True)
    return found


def test_the_write_path_is_loaded_only_on_demand():
    importers = importers_of_writes(SRC)
    tools = {name for name in importers if name.startswith("write_tools/") and name != "write_tools/__init__.py"}
    assert set(importers) - tools == {"context.py", "writes.py", "write_tools/__init__.py"}
    assert {name for name, at_import in importers.items() if at_import} - tools == {"writes.py"}


def test_the_import_scan_tells_a_lazy_import_from_an_eager_one(tmp_path):
    (tmp_path / "eager.py").write_text("from .writes import x\n")
    (tmp_path / "eager2.py").write_text("try:\n    from . import confirm\nexcept ImportError:\n    pass\n")
    (tmp_path / "lazy.py").write_text("def f():\n    from .writes import x\n")
    (tmp_path / "typing_only.py").write_text("if TYPE_CHECKING:\n    from .writes import x\n")
    (tmp_path / "none.py").write_text("from . import write_tools\n")
    assert importers_of_writes(tmp_path) == {
        "eager.py": True,
        "eager2.py": True,
        "lazy.py": False,
        "typing_only.py": False,
    }


def test_the_write_scan_would_catch_one(tmp_path):
    for i, name in enumerate(("apply.cgi", "applyapp.cgi", "netool.cgi", "set_ledg.cgi", "get_diag_ping")):
        (tmp_path / f"m{i}.py").write_text(f'URL = "/{name}"\n')
    assert len(grep_src(WRITE_ENDPOINTS, tmp_path)) == 5


def test_the_field_scan_would_catch_one(tmp_path):
    (tmp_path / "a.py").write_text('BODY = {"rc_service": x}\n')
    (tmp_path / "b.py").write_text('BODY = {"action_mode": x}\n')
    assert len(grep_src(WRITE_FIELDS, tmp_path)) == 2


def test_no_never_action_named_in_src():
    assert grep_src(NEVER_ACTIONS) == []


def test_the_never_scan_would_catch_one(tmp_path):
    names = ("restore_default", "factory_reset", "start_upgrade", "firmware_upgrade", "start_webs_upgrade")
    names += ("restart_upgrade", "re_reconnect", "restart_chpass", "remove_node", "ob_selection", "upgrade.cgi")
    for i, text in enumerate(names):
        (tmp_path / f"m{i}.py").write_text(text + "\n")
    assert len(grep_src(NEVER_ACTIONS, tmp_path)) == len(names)


def test_the_never_scan_knows_the_librarys_names():
    # If a new version of the library names one of these actions differently, the scan has to learn the name.
    from asusrouter.modules.common.command import ARActionMode, ARService

    names = r"UPGRADE|REBUILD|CHPASS|ADD_NODE|RESET_DEFAULT"
    never = {m.value for enum in (ARActionMode, ARService) for m in enum if re.search(names, m.name)}
    assert {"ob_selection", "re_reconnect", "start_upgrade", "chpass"} <= never  # both enums were really searched
    assert not [value for value in (*LIBRARY_NEVER, *sorted(never)) if not re.search(NEVER_ACTIONS, value)]


def test_the_write_scan_knows_the_librarys_write_endpoints():
    # The same for the endpoints: whatever the installed version does not call a read (or the session's own) is scanned.
    from asusrouter.modules.endpoint import AREndpoint, is_read_endpoint

    session = {AREndpoint.UNKNOWN, AREndpoint.LOGIN, AREndpoint.LOGOUT}
    others = {e.value for e in AREndpoint if e not in session and not is_read_endpoint(e)}
    assert {"applyapp.cgi", "set_ledg.cgi", "start_apply.htm"} <= others
    assert not [value for value in sorted(others) if not re.search(WRITE_ENDPOINTS, value)]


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
