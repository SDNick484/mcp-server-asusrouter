"""Keep the assumption registry and the code in step.

assumptions.py is the source of truth. This fails when:
- the code or tests cite an id that is not in the registry (a typo, or a removed assumption),
- an assumption is cited nowhere in the code or tests (nothing depends on it, so why keep it?).

- the README cites an id that is not in the registry, or leaves one out (it lists every unconfirmed behaviour a
  reader is trusting).

- HARDWARE_VALIDATION.md or HARDWARE_VALIDATION_WRITES.md has a step for every id, each step has the parts a person at
  the router needs, the table of which step confirms what agrees with the steps, and both use placeholders only.
- HARDWARE_VALIDATION.md is read-only. HARDWARE_VALIDATION_WRITES.md is the one that changes the router: it says how to
  undo each change, and has exactly one step per write tool.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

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


# What the hardware pass of 2026-12-04 recorded (HARDWARE_VALIDATION.md has the observations). A status changes
# only together with this set, the README's table, and the checklist.
VERIFIED = {"AR-001", "AR-003", "AR-004", "AR-012", "AR-013"}


def test_only_what_a_hardware_pass_recorded_is_verified():
    assert {a.id for a in ASSUMPTIONS if a.status == "hardware-verified"} == VERIFIED
    assert contradicted() == []
    assert {a.id for a in unverified()} == set(BY_ID) - VERIFIED


def test_a_note_names_the_model_the_firmware_and_the_date():
    for a in ASSUMPTIONS:
        if a.note:
            assert "ZenWiFi" in a.note and "3.0.0.6" in a.note and re.search(r"\d{4}-\d{2}-\d{2}", a.note), a.id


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
CHECKLIST = ROOT / "HARDWARE_VALIDATION.md"
WRITE_CHECKLIST = ROOT / "HARDWARE_VALIDATION_WRITES.md"
DOCS = [README, ROOT / "CHANGELOG.md", ROOT / "docs" / "OUT_OF_SCOPE.md", CHECKLIST, WRITE_CHECKLIST]


def test_readme_cites_only_real_ids():
    cited = cited_in([README])
    assert cited <= set(BY_ID), f"README cites ids that are not in the registry: {cited - set(BY_ID)}"


def test_readme_cites_every_assumption():
    # The README's "not yet confirmed" table is the reader's view of the registry: a new AR id needs a row.
    missing = set(BY_ID) - cited_in([README])
    assert not missing, f"README leaves out {sorted(missing)}: add a row to its table of unconfirmed behaviour"


def test_readme_table_gives_each_assumption_its_registry_status():
    # The README's table is the reader's view of the registry: a status recorded there must show here, and a row
    # must not claim more than the registry does.
    rows = dict(re.findall(r"^\| (AR-\d{3}) \|.*\| (\S+) \|$", README.read_text(encoding="utf-8"), re.M))
    assert rows == {a.id: f"`{a.status}`" for a in ASSUMPTIONS}


def write_table() -> list[tuple[str, str, str]]:
    """The write checklist's rows: id, the names of its write steps, and its status."""
    section = WRITE_CHECKLIST.read_text(encoding="utf-8").split("## Which write step confirms what", 1)[1]
    return re.findall(r"^\| (AR-\d{3}) \| ([^|]+) \| (\S+) \|$", section.split("\n## ", 1)[0], re.M)


def test_the_checklist_tables_give_each_assumption_its_registry_status():
    rows = dict(re.findall(r"^\| (AR-\d{3}) \| [\d, ]+ \| (\S+) \|", CHECKLIST.read_text(encoding="utf-8"), re.M))
    write_rows = {ar: status for ar, _, status in write_table()}
    assert not set(rows) & set(write_rows), "an id is confirmed by one of the two checklists, not by both"
    assert rows | write_rows == {a.id: f"`{a.status}`" for a in ASSUMPTIONS}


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


@pytest.mark.parametrize("doc", [README, CHECKLIST, WRITE_CHECKLIST], ids=lambda p: p.name)
def test_docs_use_placeholders_only(doc):
    text = doc.read_text(encoding="utf-8")
    allowed = ("192.0.2.", "198.51.100.", "203.0.113.", "127.0.0.1", "0.0.0.0", "172.17.0.1")
    versions = re.compile(r"3\.0\.0\.6")  # firmware strings look like addresses
    for ip in re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text):
        assert ip.startswith(allowed) or versions.match(ip), f"{doc.name} has a non-placeholder address: {ip}"
    # Exactly six pairs: the longer colon-separated fingerprint doctor prints is not a MAC.
    for mac in re.findall(r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:])", text):
        assert mac.upper().startswith("AA:BB:CC:00:00:"), f"{doc.name} has a non-placeholder MAC: {mac}"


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


def test_readme_links_the_checklist():
    text = README.read_text(encoding="utf-8")
    assert (ROOT / "HARDWARE_VALIDATION.md").exists()
    assert "(HARDWARE_VALIDATION.md)" in text and "(HARDWARE_VALIDATION_WRITES.md)" in text
    assert "checklist follows" not in text, "the checklist exists now: say so, do not promise it"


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


# --- HARDWARE_VALIDATION.md ---------------------------------------------------------------------------------------

STEP = re.compile(r"^### Step (\d+): (.+)$", re.M)
PARTS = ("Verifies", "Kind", "Do", "Confirms", "Contradicts", "Record")
KINDS = (
    "run now",
    "needs a physical action, service interruption",  # before the shorter one it starts with
    "needs a physical action",
    "deferred",
)


def step_parts(text: str, heading: re.Pattern[str]) -> list[dict[str, str]]:
    """Each step's parts, in order: ``{"key": ..., "title": ..., "Verifies": ..., "Kind": ..., ...}``."""
    matches = list(heading.finditer(text))
    steps: list[dict[str, str]] = []
    for i, match in enumerate(matches):
        body = text[match.end() : matches[i + 1].start() if i + 1 < len(matches) else len(text)]
        parts = {"key": match.group(1), "title": match.group(match.lastindex or 1)}
        found = list(re.finditer(r"^\*\*(\w+):\*\*[ \t]*", body, re.M))
        for j, part in enumerate(found):
            end = found[j + 1].start() if j + 1 < len(found) else len(body)
            parts[part.group(1)] = body[part.end() : end].strip()
        steps.append(parts)
    return steps


def checklist_steps() -> dict[int, dict[str, str]]:
    """The read-only checklist's steps by number."""
    return {int(parts["key"]): parts for parts in step_parts(CHECKLIST.read_text(encoding="utf-8"), STEP)}


def verified_by_step() -> dict[str, set[int]]:
    """Which steps name each id on their Verifies line."""
    out: dict[str, set[int]] = {}
    for number, parts in checklist_steps().items():
        for ar in ID.findall(parts.get("Verifies", "")):
            out.setdefault(ar, set()).add(number)
    return out


def test_checklist_steps_are_numbered_in_order_and_have_every_part():
    steps = checklist_steps()
    assert list(steps) == list(range(1, len(steps) + 1)), "steps are numbered 1, 2, 3, ... with no gaps"
    for number, parts in steps.items():
        missing = [p for p in PARTS if not parts.get(p)]
        assert not missing, f"step {number} ({parts['title']}) lacks {missing}"


def test_every_assumption_has_a_checklist_step():
    cited = cited_in([CHECKLIST, WRITE_CHECKLIST])
    assert cited <= set(BY_ID), f"a checklist cites ids that are not in the registry: {cited - set(BY_ID)}"
    missing = set(BY_ID) - set(verified_by_step()) - set(verified_by_write_step())
    assert not missing, (
        f"no step lists {sorted(missing)} on its Verifies line: add one to HARDWARE_VALIDATION.md, or to "
        "HARDWARE_VALIDATION_WRITES.md if only a write relies on it"
    )


def test_each_step_says_what_kind_it_is():
    for number, parts in checklist_steps().items():
        assert parts["Kind"].startswith(KINDS), f"step {number}: Kind must start with one of {KINDS}"


def test_deferred_and_physical_steps_are_marked():
    steps = checklist_steps()
    only = verified_by_step()

    def kinds(ar: str) -> set[str]:
        return {steps[n]["Kind"].split(".")[0] for n in only[ar]}

    assert "deferred" in kinds("AR-002")  # the next stale node
    assert "deferred" in kinds("AR-006")  # the re-pin after the next firmware update
    assert "deferred" in kinds("AR-010")  # an update on offer
    assert "needs a physical action, service interruption" in kinds("AR-009")  # the WAN cable


def test_every_step_with_an_id_records_it_in_the_registry():
    for number, parts in checklist_steps().items():
        ids = set(ID.findall(parts["Verifies"]))
        if ids:
            assert ids <= set(ID.findall(parts["Record"])), f"step {number}: Record must name each id it changes"
        else:
            assert "not tied to an AR id" in parts["Verifies"], f"step {number}: say 'not tied to an AR id'"


def test_the_table_agrees_with_the_steps():
    text = CHECKLIST.read_text(encoding="utf-8")
    section = text.split("## Which step confirms what", 1)[1].split("\n## ", 1)[0]
    rows = re.findall(r"^\| (AR-\d{3}) \| ([0-9, ]+) \|$", section, re.M)
    table = {ar: {int(n) for n in numbers.split(",")} for ar, numbers in rows}
    assert len(rows) == len(table), "one row per id"
    assert table == verified_by_step(), "the table and the steps' Verifies lines disagree"


def test_the_checklist_starts_with_the_preconditions_and_the_write_tools_off():
    text = CHECKLIST.read_text(encoding="utf-8")
    before = text.split("### Step 1:", 1)[0]
    assert "doctor --login" in before
    assert "The write tools stay off while this checklist runs" in before
    assert "`ASUSROUTER_ENABLE_WRITES` and `ASUSROUTER_ENABLE_DISRUPTIVE` stay unset" in before
    assert text.index("## Before you start") < text.index("## Steps")


# Not in either checklist: the endpoints, and the actions that are never here at any version.
NAMED_NOWHERE = (
    "apply.cgi",
    "applyapp.cgi",
    "netool.cgi",
    "set_ledg.cgi",
    "get_diag_",
    "factory reset",
)


def test_the_checklist_changes_nothing_on_the_router():
    # Read-only: it names no write endpoint, no never-ever action, and no write setting turned on.
    text = CHECKLIST.read_text(encoding="utf-8").lower()
    for forbidden in (*NAMED_NOWHERE, "confirm_token", "write step:"):
        assert forbidden not in text, forbidden
    assert "no step asks" in text and "save a setting" in text
    assert "ASUSROUTER_ENABLE_WRITES=true" not in CHECKLIST.read_text(encoding="utf-8")


# --- HARDWARE_VALIDATION_WRITES.md: the one that changes the router -----------------------------------------------

WRITE_STEP = re.compile(r"^### Write step: (.+)$", re.M)
WRITE_PARTS = ("Verifies", "Kind", "Before", "Do", "Confirms", "Contradicts", "Undo", "Record", "Result")
WRITE_KINDS = ("changes a setting", "changes a setting, service interruption", "reboot")
FRAMEWORK_STEP = "the framework"


def write_steps() -> dict[str, dict[str, str]]:
    """The write checklist's steps by name: ``the framework``, then one per write tool."""
    steps = step_parts(WRITE_CHECKLIST.read_text(encoding="utf-8"), WRITE_STEP)
    assert len({s["key"] for s in steps}) == len(steps), "two write steps have the same name"
    return {s["key"]: s for s in steps}


def verified_by_write_step() -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for name, parts in write_steps().items():
        for ar in ID.findall(parts.get("Verifies", "")):
            out.setdefault(ar, set()).add(name)
    return out


def test_there_is_one_write_step_per_write_tool_after_the_framework_one():
    from .test_write_tools import WRITE_TOOLS

    assert list(write_steps())[0] == FRAMEWORK_STEP
    assert set(write_steps()) == {FRAMEWORK_STEP, *WRITE_TOOLS}


def test_every_write_step_has_every_part_its_undo_included():
    for name, parts in write_steps().items():
        missing = [p for p in WRITE_PARTS if not parts.get(p)]
        assert not missing, f"write step {name!r} lacks {missing}"
        assert parts["Kind"].split(".")[0].strip() in WRITE_KINDS, f"write step {name!r}: Kind is one of {WRITE_KINDS}"
        ids = set(ID.findall(parts["Verifies"]))
        assert ids <= set(ID.findall(parts["Record"])), f"write step {name!r}: Record must name each id it changes"
        assert ids or "not tied to an AR id" in parts["Verifies"], f"write step {name!r}: say 'not tied to an AR id'"


def test_the_write_table_agrees_with_the_write_steps():
    rows = write_table()
    table = {ar: {name.strip() for name in names.split(",")} for ar, names, _ in rows}
    assert len(rows) == len(table), "one row per id"
    assert table == verified_by_write_step(), "the table and the write steps' Verifies lines disagree"


def test_the_write_checklist_opens_with_a_warning_a_way_back_and_switching_it_off_again():
    text = WRITE_CHECKLIST.read_text(encoding="utf-8")
    before = text.split("### Write step:", 1)[0]
    assert before.split("\n\n")[1].startswith("**Every step here changes the router.**")
    for phrase in ("A way back", "ASUSROUTER_ENABLE_WRITES=true", "take both lines out again", "Preview first"):
        assert phrase in before, phrase
    assert not STEP.search(text), "numbered steps belong to the read-only checklist"
    for forbidden in NAMED_NOWHERE:
        assert forbidden not in text.lower(), forbidden
