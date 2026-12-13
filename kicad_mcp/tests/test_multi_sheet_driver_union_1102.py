"""SR-1102 — the multi-sheet extractor could not round-trip R25 driver/consumers.

`extract_multi_sheet_spec` collected each sheet's nets as
``(sheet, name, nodes, style, direction, purpose)``. **`driver` and `consumers`
were never in that tuple**, and `merged_nets` never set them, so a multi-sheet
re-extract returned neither — no matter what the sheets said.

Worse, the design that produced the per-sheet fragments *depended* on a merge
that did not exist. `_narrow_net_endpoints` (hierarchy.py, SR-1085) deliberately
partitions `consumers` across sheets so each fragment declares only the
endpoints that live on it, and justified that by asserting the extractor
"re-merges same-name nets across sheets by *union*, so a per-fragment
projection round-trips". It did not. Even the fields it did carry would have
merged **last-writer-wins**, which silently deletes every consumer but one.

The fixture is the one that makes the difference visible: `MID`'s consumers are
`R2/1` on **stage_a** and `R3/1` on **stage_b**. Union recovers both;
last-writer-wins recovers exactly one, and looks perfectly healthy doing it.

## The carrier (defect 1, closed with SR-1411)

Defect 1 — no engine emitted the R25 intent on the default engine — is closed
by the SAME change that fixed SR-1411: ``driver`` / ``consumers`` / ``purpose``
ride as HIDDEN symbol-instance properties (``MCP_NetDriver:<net>`` …), on both
engines, because KiCad honours ``(hide yes)`` on a property and ignored it on
the free ``(text "Driver: …")`` the legacy writer used to emit. So this fixture
now round-trips through a PLAIN build: ``_narrow_net_endpoints`` partitions
MID's consumers per sheet, each sheet's carrier symbol says only what is true
there, and the extractor re-unions them. The ``_annotate`` injection this file
used to need is gone; the assertions are verbatim.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from kicad_mcp.authoring.project_builder import build_project
from kicad_mcp.authoring.sch_extractor import extract_multi_sheet_spec

TWO_STAGE = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603",
         "sheet": "stage_a", "at_mm": [100, 50]},
        {"ref": "R2", "value": "10k", "footprint": "0603",
         "sheet": "stage_a", "at_mm": [100, 53]},
        {"ref": "R3", "value": "10k", "footprint": "0603",
         "sheet": "stage_b", "at_mm": [105, 50]},
        {"ref": "C1", "value": "100n", "footprint": "0603",
         "sheet": "stage_b", "at_mm": [105, 53]},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["R1", "1"]]},
        {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"], ["R3", "1"]],
         "driver": "R1/2", "consumers": ["R2/1", "R3/1"]},
        {"name": "VOUT", "nodes": [["R3", "2"], ["C1", "1"]]},
        {"name": "GND", "nodes": [["R2", "2"], ["C1", "2"]]},
    ],
}


@pytest.fixture(scope="module")
def hierarchy(tmp_path_factory):
    """The real emitted two-sheet project (default engine, plain build). MID's
    consumers are declared once at the top level; `_narrow_net_endpoints`
    partitions them per sheet and each sheet's carrier symbol emits only its
    own (SR-1102 defect 1 / SR-1411)."""
    out = tmp_path_factory.mktemp("driver1102")
    res = build_project(TWO_STAGE, out, project_name="d1102")
    root = Path(res["files"]["sch"])
    subs = {p.name: p for p in root.parent.glob("*.kicad_sch")
            if p != root}
    assert len(subs) >= 2, sorted(subs)

    def _find(stem_hint):
        for name, p in subs.items():
            if stem_hint in name:
                return p
        pytest.skip(f"no sub-sheet matching {stem_hint!r}: {sorted(subs)}")

    a, b = _find("stage_a"), _find("stage_b")
    return root, a, b


def _mid(root: Path) -> dict:
    nets = extract_multi_sheet_spec(root)["nets"]
    mid = next((n for n in nets if n["name"] == "MID"), None)
    assert mid is not None, [n["name"] for n in nets]
    return mid


# --- the defect -------------------------------------------------------------

def test_consumers_split_across_sheets_merge_by_UNION(hierarchy):
    """THE issue. `R2/1` is declared on stage_a and `R3/1` on stage_b; a
    last-writer-wins merge keeps exactly one and looks healthy."""
    root, _a, _b = hierarchy
    assert sorted(_mid(root).get("consumers") or []) == ["R2/1", "R3/1"]


def test_the_driver_survives_the_round_trip(hierarchy):
    """`driver` was dropped outright — the tuple never carried it."""
    root, _a, _b = hierarchy
    assert _mid(root).get("driver") == "R1/2"


def test_a_net_with_no_annotations_gains_neither_key(hierarchy):
    """The control. Without it, a merge that stamped empty keys on every net
    would pass the two tests above."""
    root, _a, _b = hierarchy
    nets = {n["name"]: n for n in extract_multi_sheet_spec(root)["nets"]}
    for name in ("VIN", "VOUT", "GND"):
        if name in nets:
            assert "driver" not in nets[name], name
            assert "consumers" not in nets[name], name


def test_nodes_are_unaffected_by_the_endpoint_merge(hierarchy):
    """The endpoint fields must not perturb connectivity — the thing every
    other consumer of this extractor depends on."""
    root, _a, _b = hierarchy
    got = {n["name"]: sorted(tuple(x) for x in n["nodes"])
           for n in extract_multi_sheet_spec(root)["nets"]}
    want = {n["name"]: sorted(tuple(x) for x in n["nodes"])
            for n in TWO_STAGE["nets"]}
    assert got == want


# --- defect 1 is closed: pin the carrier, per sheet ---------------------------

def test_each_sheet_carries_only_its_own_endpoints_as_hidden_properties(hierarchy):
    """The per-sheet projection is what the union merge exists for. stage_a
    holds the driver R1/2 and consumer R2/1; stage_b holds only R3/1 — as
    hidden ``MCP_Net*`` properties, never as ``(text "Driver: …")``."""
    _root, a, b = hierarchy
    ta, tb = a.read_text(), b.read_text()
    assert '(property "MCP_NetDriver:MID" "R1/2"' in ta
    assert '(property "MCP_NetConsumers:MID" "R2/1"' in ta
    assert '(property "MCP_NetConsumers:MID" "R3/1"' in tb
    assert "MCP_NetDriver:MID" not in tb, "the driver lives on stage_a only"
    for t in (ta, tb):
        assert not re.findall(r'\(text "((?:Driver|Consumers):[^"]*)"', t)


def test_the_round_trip_is_a_plain_build_on_the_default_engine(tmp_path):
    """No injection, no engine pin: what `build_project` ships re-extracts
    to the declared endpoints. This is the assertion the docstring of
    `_narrow_net_endpoints` once made without a test behind it."""
    res = build_project(TWO_STAGE, tmp_path, project_name="d1102b")
    root = Path(res["files"]["sch"])
    mid = _mid(root)
    assert mid.get("driver") == "R1/2"
    assert sorted(mid.get("consumers") or []) == ["R2/1", "R3/1"]
