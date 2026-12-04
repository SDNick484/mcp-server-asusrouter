"""Keep the assumption registry and the code in step.

assumptions.py is the source of truth. This fails when:
- the code or tests cite an id that is not in the registry (a typo, or a removed assumption),
- an assumption is cited nowhere in the code or tests (nothing depends on it, so why keep it?).

- the README cites an id that is not in the registry, or leaves one out (it lists every unconfirmed behaviour a
  reader is trusting).

The HARDWARE_VALIDATION.md check arrives with that document (plan Task 13).
"""

from __future__ import annotations

import json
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


# --- the README ---------------------------------------------------------------------------------------------------

README = ROOT / "README.md"
DOCS = [README, ROOT / "CHANGELOG.md", ROOT / "docs" / "OUT_OF_SCOPE.md"]


def test_readme_cites_only_real_ids():
    cited = cited_in([README])
    assert cited <= set(BY_ID), f"README cites ids that are not in the registry: {cited - set(BY_ID)}"


def test_readme_cites_every_assumption():
    # The README's "not yet confirmed" table is the reader's view of the registry: a new AR id needs a row.
    missing = set(BY_ID) - cited_in([README])
    assert not missing, f"README leaves out {sorted(missing)}: add a row to its table of unconfirmed behaviour"


def test_readme_says_every_assumption_is_unconfirmed():
    # The README states that nothing is hardware-verified. Once the hardware pass records one, this fails until the
    # README says which.
    assert unverified() == list(ASSUMPTIONS)
    assert "simulator-only" in README.read_text(encoding="utf-8")


def test_changelog_does_not_undercount_the_registry():
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    last = max(BY_ID)
    for match in re.finditer(r"AR-001 to (AR-\d{3})", text):
        assert match.group(1) == last, f"CHANGELOG says the registry ends at {match.group(1)}; it ends at {last}"


# --- what the documents may and may not say -----------------------------------------------------------------------


def test_docs_have_no_en_or_em_dashes():
    for path in DOCS:
        text = path.read_text(encoding="utf-8")
        assert not re.search("[\u2013\u2014]", text), f"{path.name}: use a comma, colon, or period instead of a dash"


def test_readme_uses_placeholders_only():
    text = README.read_text(encoding="utf-8")
    allowed = ("192.0.2.", "198.51.100.", "203.0.113.", "127.0.0.1", "0.0.0.0", "172.17.0.1")
    versions = re.compile(r"3\.0\.0\.6")  # firmware strings look like addresses
    for ip in re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text):
        assert ip.startswith(allowed) or versions.match(ip), f"README has a non-placeholder address: {ip}"
    # Exactly six pairs: the longer colon-separated fingerprint doctor prints is not a MAC.
    for mac in re.findall(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:])", text):
        assert mac.upper().startswith("AA:BB:CC:00:00:"), f"README has a non-placeholder MAC: {mac}"


def test_readme_json_examples_are_valid_json():
    # Trimmed lists are cut and said so in the text around the block; the block itself stays parseable.
    blocks = re.findall(r"```json\n(.*?)```", README.read_text(encoding="utf-8"), flags=re.S)
    assert blocks, "the README shows example output"
    for block in blocks:
        json.loads(block)


def test_readme_names_every_tool_and_setting():
    from asusrouter_mcp.server import TOOL_ORDER

    text = README.read_text(encoding="utf-8")
    assert [t for t in TOOL_ORDER if t not in text] == []
    source = "".join((ROOT / "src" / "asusrouter_mcp" / f).read_text(encoding="utf-8") for f in ("config.py", "cli.py"))
    variables = set(re.findall(r"\b(?:ASUSROUTER|MCP_HTTP)_[A-Z0-9_]+\b", source))
    assert [v for v in sorted(variables) if v not in text] == []


def test_readme_does_not_point_at_a_missing_checklist():
    # HARDWARE_VALIDATION.md arrives with plan Task 13; until it exists the README may not name it.
    if not (ROOT / "HARDWARE_VALIDATION.md").exists():
        assert "HARDWARE_VALIDATION" not in README.read_text(encoding="utf-8")


def test_out_of_scope_names_the_never_list_and_the_refused_features():
    text = (ROOT / "docs" / "OUT_OF_SCOPE.md").read_text(encoding="utf-8").lower()
    for phrase in (
        "firmware flash",
        "factory reset",
        "aimesh rebuild",
        "admin credential",
        "ssh",
        "nvram",
        "mqtt",
        "json http api",
        "remediation",
    ):
        assert phrase in text, phrase
