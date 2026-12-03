"""Keep the assumption registry and the code in step.

assumptions.py is the source of truth. This fails when:
- the code or tests cite an id that is not in the registry (a typo, or a removed assumption),
- an assumption is cited nowhere in the code or tests (nothing depends on it, so why keep it?).

The README and HARDWARE_VALIDATION.md checks arrive with those documents (plan Tasks 12 and 13).
"""

from __future__ import annotations

import re
from pathlib import Path

from asusrouter_mcp.assumptions import ASSUMPTIONS, BY_ID, contradicted, unverified

ROOT = Path(__file__).parent.parent
ID = re.compile(r"\bAR-\d{3}\b")

# Relied on by code that lands with plan Task 2 (the client's session handling, AR-005, and the TLS pin advice,
# AR-006), which is built in parallel with this registry. Remove an id here once that code cites it.
NOT_YET_CITED = {"AR-005", "AR-006"}


def cited_in(paths: list[Path]) -> set[str]:
    return {m for path in paths for m in ID.findall(path.read_text(encoding="utf-8"))}


def test_ids_are_unique_well_formed_and_numbered_in_order():
    ids = [a.id for a in ASSUMPTIONS]
    assert len(ids) == len(set(ids))
    assert all(ID.fullmatch(i) for i in ids)
    assert ids == sorted(ids)


def test_the_spec_registry_is_all_here():
    assert set(BY_ID) >= {f"AR-00{n}" for n in range(1, 8)}


def test_every_claim_has_a_source():
    for a in ASSUMPTIONS:
        assert a.source.strip(), a.id


def test_verified_ones_say_what_was_seen():
    for a in ASSUMPTIONS:
        if a.status != "simulator-only":
            assert a.note, f"{a.id}: say which unit, which firmware, and what was seen"


def test_nothing_is_verified_before_the_hardware_pass():
    assert unverified() == list(ASSUMPTIONS) and contradicted() == []


def test_code_cites_only_real_ids_and_every_id_is_used():
    code = sorted((ROOT / "src").rglob("*.py")) + sorted((ROOT / "tests").glob("test_*.py"))
    code = [p for p in code if p.name not in ("assumptions.py", "test_assumptions.py")]
    cited = cited_in(code)
    assert cited <= set(BY_ID), cited - set(BY_ID)
    assert set(BY_ID) - NOT_YET_CITED <= cited, f"assumptions nothing cites: {set(BY_ID) - NOT_YET_CITED - cited}"


def test_citations_use_the_marker():
    # A citation reads "ASSUMPTION AR-001" so a grep for the marker finds every dependency.
    code = sorted((ROOT / "src").rglob("*.py")) + sorted((ROOT / "tests").glob("test_*.py"))
    for path in code:
        if path.name in ("assumptions.py", "test_assumptions.py"):
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if ID.search(line):
                assert "ASSUMPTION AR-" in line, f"{path.name}: {line.strip()}"
