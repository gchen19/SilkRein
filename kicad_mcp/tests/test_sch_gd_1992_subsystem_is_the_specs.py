"""SR-1992 — the symbol's ``Subsystem`` property says what the SPEC said.

``sch_gd``'s grouping folds a support-only block (R/C/L/D appendages, no IC) into the
block it shares the most nets with. It recorded that by writing ``part.subsystem`` — the
field the symbol's ``Subsystem`` property is emitted from. So a layout heuristic's
bookkeeping shipped as a user-visible property of the schematic and, through the SR-1797
parity sync, of the board:

* a spec that names no subsystem at all came out with ``Subsystem: subsystem_0`` on its
  passives (``flasher_astable``: 4 parts; 19 of the corpus's emit goldens, 157 parts);
* a spec that DID name one came out renamed (``bq25622_charger``'s ``led`` pair shipped as
  ``charger``; ``indicator_not_anchored``'s ``indicator`` pair as ``core``).

The grouping's assignment now lives on ``PartSpec.layout_group`` (writer-owned, never
parsed, never emitted) and layout reads it through ``layout_group_of``; ``subsystem`` is
left as the spec gave it. The LAYOUT is unchanged — the folded parts are still drawn inside
their host's cluster box — which the emit goldens hold (they moved by ``Subsystem`` property
lines only) and the last test here pins directly.
"""
from __future__ import annotations

import json
import re

import pytest

from kicad_mcp.authoring.pcb.spec_model import layout_group_of
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from kicad_mcp.authoring.sch_gd.ir import NetGraph
from kicad_mcp.authoring.sch_gd.layer3_judgment.grouping import build_layout_plan
from kicad_mcp.authoring.sch_gd.verification import golden as gh

_INSTANCE = re.compile(r"\n\t\(symbol\b")


def _emitted_subsystems(sch_text: str) -> dict[str, set]:
    """``{ref: {the Subsystem value on each of its placed symbols, None when absent}}``."""
    out: dict[str, set] = {}
    for block in _INSTANCE.split(sch_text)[1:]:
        if "(lib_id" not in block:
            continue
        ref = re.search(r'\(property "Reference" "([^"]+)"', block)
        sub = re.search(r'\(property "Subsystem" "([^"]*)"', block)
        if ref and not ref.group(1).startswith("#"):
            out.setdefault(ref.group(1), set()).add(sub.group(1) if sub else None)
    return out


def _spec_subsystems(spec: dict) -> dict[str, set]:
    out: dict[str, set] = {}
    for p in spec["parts"]:
        said = p.get("subsystem") or (p.get("properties") or {}).get("Subsystem") or None
        out.setdefault(p["ref"], set()).add(said)
    return out


def _not_what_the_spec_said(spec: dict, sch_text: str) -> dict:
    said = _spec_subsystems(spec)
    return {ref: (sorted(map(str, said.get(ref, {None}))), sorted(map(str, got)))
            for ref, got in _emitted_subsystems(sch_text).items()
            if not got <= said.get(ref, {None})}


def _emit(fixture: str) -> str:
    combo = json.loads((gh.GOLDEN_DIR / f"{fixture}.combo.json").read_text())["combo"]
    return gh.emit_fixed(fixture, combo)


# --- the emitted property --------------------------------------------------------------------

@pytest.mark.parametrize("fixture, folded, host", [
    # the spec names no subsystem: Louvain's ``subsystem_0`` used to reach four symbols
    ("flasher_astable", ["LED1", "LED2", "RL1", "RL2"], "subsystem_0"),
    # the spec names one, and the fold used to rename it on the symbol
    ("bq25622_charger", ["D1", "R3"], "charger"),
    ("indicator_not_anchored", ["D1", "R1"], "core"),
])
def test_the_emitted_subsystem_is_the_specs_and_the_fold_still_lays_out(fixture, folded, host):
    spec = gh.load_spec(fixture)
    text = _emit(fixture)
    emitted = _emitted_subsystems(text)
    assert set(folded) <= set(emitted), "control: the fixture places the folded parts"
    # THE fix: nothing on the sheet claims a subsystem the spec did not give it.
    assert _not_what_the_spec_said(spec, text) == {}
    said = _spec_subsystems(spec)
    for ref in folded:
        assert emitted[ref] == said[ref]
        assert host not in emitted[ref], "control: the fold's host is not the spec's value"
    # …and the fold itself is still there: the cluster box is still drawn from the
    # grouping's assignment. It is TITLED only with a name the spec gave (SR-2003): the
    # Louvain ``subsystem_0`` is the grouping's own word and is not drawn.
    assert "(color 120 120 120 180)" in text
    spec_named = {p.get("subsystem") for p in spec["parts"]}
    assert (f'(text_box "{host}"' in text) is (host in spec_named)


def test_the_grouping_records_its_fold_off_the_spec_field():
    """``build_layout_plan`` on a spec with no subsystem hints: the support-only Louvain
    community is folded into its host — on ``layout_group``; ``subsystem`` stays ``None``."""
    circuit = parse_spec(gh.load_spec("flasher_astable"), strict=False)
    assert not [p for p in circuit.parts if p.subsystem], "control: the spec names none"
    plan = build_layout_plan(NetGraph(spec=circuit))
    assert plan.merged_support, "control: this spec folds a support block"
    folded = {p.ref: p.layout_group for p in circuit.parts if p.layout_group}
    assert folded == dict.fromkeys(["LED1", "LED2", "RL1", "RL2"], "subsystem_0")
    assert [p.ref for p in circuit.parts if p.subsystem] == []
    block_of = {r: b.id for b in plan.blocks for r in b.member_refs}
    for part in circuit.parts:
        if part.layout_group:               # the fold agrees with the plan's own blocks
            assert layout_group_of(part) == block_of[part.ref]
        else:                               # no fold: the layout group IS the spec's
            assert layout_group_of(part) is None


def test_a_named_subsystem_survives_the_fold():
    circuit = parse_spec(gh.load_spec("bq25622_charger"), strict=False)
    before = {p.ref: p.subsystem for p in circuit.parts}
    assert before["D1"] == before["R3"] == "led"
    build_layout_plan(NetGraph(spec=circuit))
    assert {p.ref: p.subsystem for p in circuit.parts} == before
    by_ref = {p.ref: p for p in circuit.parts}
    assert layout_group_of(by_ref["D1"]) == layout_group_of(by_ref["R3"]) == "charger"
    assert layout_group_of(by_ref["U1"]) == "charger" and by_ref["U1"].layout_group is None


def test_layout_group_is_not_a_spec_input():
    """Writer-owned: a spec cannot set it, so it can never arrive from outside the writer."""
    spec = gh.load_spec("flasher_astable")
    spec["parts"][0] = {**spec["parts"][0], "layout_group": "smuggled"}
    assert {p.layout_group for p in parse_spec(spec, strict=False).parts} == {None}


# --- the standing gate: every committed golden --------------------------------------------------

def test_no_emit_golden_carries_a_subsystem_the_spec_did_not_give():
    """Cheap whole-corpus form of the first test: the committed goldens are what the writer
    emits (``test_emit_golden_fast`` holds them byte-for-byte), so reading THEM covers every
    fixture without an emit. 21 goldens / 161 parts failed this before SR-1992."""
    offenders, seen = {}, 0
    for fixture in gh.list_fixtures("all"):
        golden = gh.GOLDEN_DIR / f"{fixture}.canon.sch"
        if not golden.exists():
            continue
        seen += 1
        bad = _not_what_the_spec_said(gh.load_spec(fixture), golden.read_text())
        if bad:
            offenders[fixture] = bad
    assert seen >= 100, "control: the corpus is being read"
    assert offenders == {}


def test_the_board_only_prediction_no_longer_builds_a_layout_plan(monkeypatch):
    """SR-1989 called ``build_layout_plan`` from ``spec_schematic_identity`` ONLY to reproduce
    the leak. With the leak gone the prediction is the spec's own field — and must not grow
    the dependency back."""
    from kicad_mcp.authoring import spec_schematic_identity as ssi
    from kicad_mcp.authoring.sch_gd.layer3_judgment import grouping

    def boom(*_a, **_k):
        pytest.fail("the prediction built a layout plan")
    monkeypatch.setattr(grouping, "build_layout_plan", boom)
    for fixture, want in (("flasher_astable", {}),                       # the spec names none
                          ("bq25622_charger", {"D1": "led", "R3": "led"})):  # …and here, its own
        spec = gh.load_spec(fixture)
        ident = ssi.identity_from_spec(parse_spec(spec), spec,
                                       extra_lib_symbols=spec.get("_lib_symbols"))
        assert ident["not_derived"] == [], "control: the prediction ran to the end"
        said = {r: f["Subsystem"] for r, f in ident["fields"].items() if "Subsystem" in f}
        assert {r: said.get(r) for r in want} == want
        assert said == {p["ref"]: p["subsystem"] for p in spec["parts"] if p.get("subsystem")}
