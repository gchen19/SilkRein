"""SR-2460 — an authored sheet the planner would split ships split only when sch_gd's own
drawing of it WHOLE crowds its labels.

Before: on a spec whose author named >= 2 sheets, the real-estate planner's pages
replaced every authored sheet its legacy ``Cluster.pack`` probe called an overflow.
Measured on main dc4edb2f, the judge prefers those pages on rp2040_min's flash_debug
and usb_power (12-17 eyeball label collisions whole) and prefers the AUTHOR's sheet on
mcu (1 collision). What this file locks:

1. the signal: which scorer kinds count, in which lens, on which tiers;
2. the rule: ``count >= LABEL_COLLISION_THRESHOLD`` splits, below keeps whole, per
   authored sheet, and the report says so;
3. reach: flat / single-sheet / non-authored specs, ``auto_split=False`` and
   ``auto_split="force"`` never run the probe emit (byte-identical to before);
4. a failed probe leaves the planner's pages and warns — it does not refuse the build.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

import kicad_mcp.authoring.authored_split_gate as gate
import kicad_mcp.authoring.sch.cluster_sheet_planner as planner_mod
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import CircuitSpec, PartSpec

_CS = Path(__file__).resolve().parent / "datasets" / "cross_sheet"


def _mk(ref, sheet, subsystem="A"):
    return PartSpec(ref=ref, value="x", footprint="0603", subsystem=subsystem, sheet=sheet)


def _planned():
    """The author's two sheets (left: R1 R2, right: R3 R4) after a planner that halved
    ``left`` and left ``right`` alone, with the matching ``auto_split`` report."""
    circuit = CircuitSpec(parts=[_mk("R1", "left_p1"), _mk("R2", "left_p2"),
                                 _mk("R3", "right"), _mk("R4", "right")], nets=[])
    authored = {"R1": "left", "R2": "left", "R3": "right", "R4": "right"}
    info = {"applied": True, "skipped_reason": None,
            "split_report": {"left": ["left_p1", "left_p2"], "right": ["right"]},
            "pages": [{"sheet": "left_p1", "from": "left", "part_count": 1, "refs": ["R1"]},
                      {"sheet": "left_p2", "from": "left", "part_count": 1, "refs": ["R2"]},
                      {"sheet": "right", "from": "right", "part_count": 2, "refs": ["R3", "R4"]}],
            "warnings": []}
    return circuit, info, authored


def _emit(seen):
    def emit_whole(circuit, out_dir):
        seen.append({p.ref: p.sheet for p in circuit.parts})
        return {"sub_sheets": [{"name": s, "path": str(Path(out_dir) / f"{s}.kicad_sch")}
                               for s in sorted({p.sheet for p in circuit.parts})]}
    return emit_whole


def _counts(monkeypatch, by_sheet):
    def fake(path):
        n = by_sheet[Path(path).stem]
        return {"count": n, "kinds": {"label_over_pin_text": n}}
    monkeypatch.setattr(gate, "label_collisions", fake)


# --- 1. the signal ----------------------------------------------------------------------

@pytest.mark.parametrize("kind, counted", [
    ("label_over_pin_text", True), ("label_inside_body", True),
    ("label_crossed_by_foreign_wire", True), ("wire_across_label_flag", True),
    ("same_net_label_overlap", True),
    ("structural_pin_label", False), ("wire_over_pin_text", False),
    ("sub_threshold_graze", False), ("pin_text_over_pin_text", False)])
def test_which_kinds_are_label_collisions(kind, counted):
    assert gate.is_label_collision(kind) is counted


def test_label_collisions_counts_the_eyeball_lens_and_skips_cosmetic(monkeypatch):
    asked = {}
    def fake_report(path, *, lens, resolve_item_names, composition):
        asked.update(lens=lens)
        assert composition is False      # #158: the build path skips the report-only block
        return {"ok": True, "violations": {
            "lethal": [], "hard": [{"kind": "label_inside_body"}, {"kind": "wire_through_body"}],
            "soft": [{"kind": "label_over_annotation"}, {"kind": "label_over_annotation"}],
            "cosmetic": [{"kind": "label_over_annotation"}]}}
    import kicad_mcp.schematic_inspect as si
    monkeypatch.setattr(si, "score_schematic_report", fake_report)
    assert gate.label_collisions("x.kicad_sch") == {
        "count": 3, "kinds": {"label_inside_body": 1, "label_over_annotation": 2}}
    assert asked == {"lens": "eyeball"}


def test_label_collisions_raises_when_the_sheet_cannot_be_scored(monkeypatch):
    import kicad_mcp.schematic_inspect as si
    monkeypatch.setattr(si, "score_schematic_report",
                        lambda *a, **k: {"ok": False, "error": "boom"})
    with pytest.raises(RuntimeError, match="boom"):
        gate.label_collisions("x.kicad_sch")


def test_threshold_is_the_preregistered_one():
    """Pre-registered on SR-2460 before the head was built; moving it needs a new judge
    run, not an edit."""
    assert gate.LABEL_COLLISION_THRESHOLD == 6


# --- 2. the rule ------------------------------------------------------------------------

def test_an_uncrowded_authored_sheet_is_kept_whole(monkeypatch):
    circuit, info, authored = _planned()
    seen = []
    _counts(monkeypatch, {"left": gate.LABEL_COLLISION_THRESHOLD - 1})
    out, rep = gate.gate_authored_splits(circuit, info, authored, mode=True,
                                         emit_whole=_emit(seen))
    assert seen == [{"R1": "left", "R2": "left", "R3": "right", "R4": "right"}], \
        "the probe lays the candidate sheet out WHOLE, once"
    assert {p.ref: p.sheet for p in out.parts} == authored
    assert rep["split_report"] == {"left": ["left"], "right": ["right"]}
    assert sorted((pg["sheet"], pg["from"], pg["part_count"]) for pg in rep["pages"]) == [
        ("left", "left", 2), ("right", "right", 2)]
    d = rep["density"]
    assert (d["signal"], d["lens"], d["threshold"]) == ("label_collisions", "eyeball", 6)
    assert d["sheets"] == {"left": {
        "label_collisions": 5, "kinds": {"label_over_pin_text": 5},
        "decision": "kept_whole", "planner_pages": ["left_p1", "left_p2"]}}
    assert "probe_seconds" in d
    assert info["split_report"]["left"] == ["left_p1", "left_p2"], "the input report is not mutated"


def test_a_crowded_authored_sheet_takes_the_planners_pages(monkeypatch):
    circuit, info, authored = _planned()
    _counts(monkeypatch, {"left": gate.LABEL_COLLISION_THRESHOLD})
    out, rep = gate.gate_authored_splits(circuit, info, authored, mode=True,
                                         emit_whole=_emit([]))
    assert out is circuit
    assert rep["split_report"] == info["split_report"] and rep["pages"] == info["pages"]
    assert rep["density"]["sheets"]["left"]["decision"] == "split"
    assert rep["density"]["sheets"]["left"]["label_collisions"] == 6


def test_the_decision_is_per_authored_sheet(monkeypatch):
    circuit, info, authored = _planned()
    circuit = replace(circuit, parts=[_mk("R1", "left_p1"), _mk("R2", "left_p2"),
                                      _mk("R3", "right_p1"), _mk("R4", "right_p2")])
    info["split_report"]["right"] = ["right_p1", "right_p2"]
    info["pages"] = [{"sheet": f"{s}_p{i}", "from": s, "part_count": 1, "refs": [r]}
                     for s, i, r in (("left", 1, "R1"), ("left", 2, "R2"),
                                     ("right", 1, "R3"), ("right", 2, "R4"))]
    _counts(monkeypatch, {"left": 0, "right": 40})
    out, rep = gate.gate_authored_splits(circuit, info, authored, mode=True,
                                         emit_whole=_emit([]))
    assert {p.ref: p.sheet for p in out.parts} == {
        "R1": "left", "R2": "left", "R3": "right_p1", "R4": "right_p2"}
    assert rep["split_report"] == {"left": ["left"], "right": ["right_p1", "right_p2"]}
    assert {n: s["decision"] for n, s in rep["density"]["sheets"].items()} == {
        "left": "kept_whole", "right": "split"}


# --- 3. reach ---------------------------------------------------------------------------

def _never(*a, **k):
    pytest.fail("the probe emit must not run here")


@pytest.mark.parametrize("mode", [False, "force"])
def test_opt_outs_never_probe(mode):
    circuit, info, authored = _planned()
    out, rep = gate.gate_authored_splits(circuit, info, authored, mode=mode, emit_whole=_never)
    assert out is circuit and rep is info and "density" not in rep


def test_a_non_authored_or_unsplit_spec_never_probes():
    circuit, info, authored = _planned()
    out, rep = gate.gate_authored_splits(circuit, info, None, mode=True, emit_whole=_never)
    assert out is circuit and rep is info
    info["split_report"]["left"] = ["left"]
    out, rep = gate.gate_authored_splits(circuit, info, authored, mode=True, emit_whole=_never)
    assert out is circuit and rep is info
    out, rep = gate.gate_authored_splits(circuit, {**info, "applied": False}, authored,
                                         mode=True, emit_whole=_never)
    assert "density" not in rep


def test_authored_sheet_of():
    assert gate.authored_sheet_of([_mk("R1", "a"), _mk("R2", "b")]) == {"R1": "a", "R2": "b"}
    assert gate.authored_sheet_of([_mk("R1", "a"), _mk("R2", "a")]) is None      # one sheet
    assert gate.authored_sheet_of([_mk("R1", "a"), _mk("R2", None)]) is None     # partial
    assert gate.authored_sheet_of([_mk("R1", None), _mk("R2", None)]) is None    # flat
    assert gate.authored_sheet_of([]) is None


def test_check_auto_split():
    assert gate.check_auto_split(True) is True and gate.check_auto_split(False) is False
    assert gate.check_auto_split("force") == "force"
    with pytest.raises(ValueError, match="auto_split"):
        gate.check_auto_split("forced")


# --- 4. a failed probe ------------------------------------------------------------------

def test_a_failed_probe_keeps_the_planners_pages_and_warns():
    circuit, info, authored = _planned()
    def boom(circuit, out_dir):
        raise KeyError("U9")
    out, rep = gate.gate_authored_splits(circuit, info, authored, mode=True, emit_whole=boom)
    assert out is circuit and rep["split_report"] == info["split_report"]
    assert "KeyError" in rep["density"]["error"] and "sheets" not in rep["density"]
    # SR-3354: a KeyError is not a probe that could not run — it is a defect, said beside it
    assert rep["density"]["check_error"]["type"] == "KeyError"
    assert len(rep["warnings"]) == 2 and "unmeasured" in rep["warnings"][0]
    assert "defect in the check" in rep["warnings"][1]
    assert info["warnings"] == []


# --- end to end -------------------------------------------------------------------------

def _halve_first_sheet(circuit, half_extents, *, catalog=None):
    """Stand-in planner: split the alphabetically first sheet in two, leave the rest."""
    first = min(p.sheet for p in circuit.parts)
    names = [f"{first}_p1", f"{first}_p2"]
    refs = [p.ref for p in circuit.parts if p.sheet == first]
    to = {r: names[i % 2] for i, r in enumerate(refs)}
    report = {s: [s] for s in {p.sheet for p in circuit.parts}}
    report[first] = names
    return replace(circuit, parts=[replace(p, sheet=to.get(p.ref, p.sheet))
                                   for p in circuit.parts]), report


@pytest.mark.parametrize("count, mode, sheets, decision", [
    (0, True, ["sheet_a", "sheet_b"], "kept_whole"),
    (99, True, ["sheet_a_p1", "sheet_a_p2", "sheet_b"], "split"),
    (0, "force", ["sheet_a_p1", "sheet_a_p2", "sheet_b"], None),
    (99, False, ["sheet_a", "sheet_b"], None)])
def test_build_project_end_to_end(tmp_path, monkeypatch, count, mode, sheets, decision):
    """The real build on a 6-part two-sheet fixture with a planner that proposes a split
    of ``sheet_a``: what ships follows the measured count, the report carries the
    decision, and the netlist partition holds either way."""
    import json
    monkeypatch.setattr(planner_mod, "plan_sheet_assignments", _halve_first_sheet)
    monkeypatch.setattr(gate, "label_collisions",
                        lambda path: {"count": count, "kinds": {}})
    spec = json.loads((_CS / "cross_sheet_with_local_routing.spec.json").read_text())
    r = build_project(spec, tmp_path, project_name="p", engine="sch_gd",
                      strict_footprints=False, auto_split=mode)
    assert r["ok"] is True
    assert sorted(s["name"] for s in r["sub_sheets"]) == sheets
    assert r["netlist_partition"]["ok"] is True
    a = r["auto_split"]
    if decision is None:
        assert "density" not in a
    else:
        assert a["density"]["sheets"]["sheet_a"]["decision"] == decision
        assert a["density"]["sheets"]["sheet_a"]["planner_pages"] == ["sheet_a_p1", "sheet_a_p2"]
    assert sorted(pg["sheet"] for pg in a["pages"]) == (
        sheets if mode is not False else ["sheet_a_p1", "sheet_a_p2", "sheet_b"])
