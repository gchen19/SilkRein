"""SR-338 — auto-split opt-out + explicit-author-intent gate in build_project.

The real-estate auto-splitter (``sch/cluster_sheet_planner.plan_sheet_assignments``)
used to run UNCONDITIONALLY and could partition an explicitly single-sheet spec
into sub-sheets, after which ``engine='sch_gd'`` hard-raised NotImplementedError
with no opt-out. (SR-706 has since taught sch_gd to emit multi-sheet, so that raise
is gone — but honouring author intent is still the point of these tests: a spec
that says "one sheet" must stay one sheet.) These tests lock the two SR-338 fixes:

1. **Author intent wins** — a spec where every part explicitly declares the SAME
   ``"sheet"`` is never auto-split (the planner runs dry-run-only for the
   overflow warning), so sch_gd proceeds even when the shelf-pack fit test would
   have split the sheet.
2. **``auto_split=False``** forces the spec's own sheet layout (a flat spec
   stays single-sheet) and surfaces the would-have-split overflow as a warning
   in the result instead of failing.

Default behavior on a flat spec (no explicit sheets) is unchanged: the planner
still runs and its split is applied — which now FANS OUT into real sub-sheets
under either engine rather than raising (SR-706).

The overflow condition is simulated by monkeypatching the planner module's
``plan_sheet_assignments`` with an always-split fake (build_project imports it
from the module at call time), so the tests don't need a 100-part fixture to
force a genuine geometric overflow.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import kicad_mcp.authoring.sch.cluster_sheet_planner as planner_mod
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec

_FX = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"


def _spec_explicit_main() -> dict:
    """opamp_inverter fixture: every part already declares ``"sheet": "main"``."""
    spec = json.loads((_FX / "opamp_inverter" / "spec.json").read_text())
    assert all(p.get("sheet") == "main" for p in spec["parts"])
    return spec


def _spec_flat() -> dict:
    """Same fixture with the ``sheet`` keys stripped (parser defaults to None)."""
    spec = _spec_explicit_main()
    for p in spec["parts"]:
        p.pop("sheet", None)
    return spec


def _always_split_planner(calls):
    """A stand-in for plan_sheet_assignments that ALWAYS reports overflow and
    splits every sheet's parts across two sub-sheets (the SR-338 failure mode)."""

    def fake(circuit, half_extents, *, catalog=None):
        calls.append(True)
        by_sheet = {}
        for p in circuit.parts:
            by_sheet.setdefault(p.sheet, []).append(p)
        new_parts, report = [], {}
        for sheet_name, parts in by_sheet.items():
            base = sheet_name or "sheet"
            key = sheet_name if sheet_name is not None else "_flat"
            names = [f"{base}_p1", f"{base}_p2"]
            report[key] = names
            for i, p in enumerate(parts):
                new_parts.append(replace(p, sheet=names[i % 2]))
        return replace(circuit, parts=new_parts), report

    return fake


def test_explicit_same_sheet_not_split_and_sch_gd_proceeds(tmp_path, monkeypatch):
    """Fix 1: every part explicitly on the same sheet ⇒ the planner's split is
    NOT applied (even when it says overflow) and engine='sch_gd' emits a
    single-sheet bundle instead of raising NotImplementedError."""
    calls = []
    monkeypatch.setattr(
        planner_mod, "plan_sheet_assignments", _always_split_planner(calls))
    spec = _spec_explicit_main()
    r = build_project(spec, tmp_path, project_name="afe", engine="sch_gd")
    assert r["ok"] is True
    assert calls, "planner should still dry-run for the overflow warning"
    # Author intent honored: no hierarchical fan-out.
    assert "sub_sheets" not in r
    assert Path(r["files"]["sch"]).exists()
    sch_txt = Path(r["files"]["sch"]).read_text()
    for p in parse_spec(spec, strict=False).parts:
        assert sch_txt.count(f'(reference "{p.ref}")') == 1, p.ref
    # Result surfaces the skip + the would-have-split overflow warning.
    a = r["auto_split"]
    assert a["applied"] is False
    assert a["skipped_reason"] == "author_explicit_single_sheet"
    assert a["split_report"] == {"main": ["main_p1", "main_p2"]}
    assert a["warnings"] and "overflows" in a["warnings"][0]


def test_auto_split_false_forces_single_sheet(tmp_path, monkeypatch):
    """Fix 2: auto_split=False keeps a flat spec on one sheet even when the
    planner would split it; the overflow is a result warning, not a failure."""
    calls = []
    monkeypatch.setattr(
        planner_mod, "plan_sheet_assignments", _always_split_planner(calls))
    spec = _spec_flat()
    r = build_project(spec, tmp_path, project_name="flat", auto_split=False)
    assert r["ok"] is True
    assert "sub_sheets" not in r          # single-sheet emission path
    assert Path(r["files"]["sch"]).exists()
    a = r["auto_split"]
    assert a["applied"] is False
    assert a["skipped_reason"] == "auto_split=False"
    assert a["warnings"] and "auto_split=False" in a["warnings"][0]


def test_default_flat_spec_planner_still_splits(tmp_path, monkeypatch):
    """Unchanged default: a flat spec (no explicit sheets) still goes through
    the planner and an overflow split is APPLIED.

    This used to assert via sch_gd's single-sheet ``NotImplementedError``. SR-706
    made sch_gd emit multi-sheet, so the raise is gone and the split is observed
    DIRECTLY instead — the planner ran, and the build really did produce more than
    one sheet. That is the property the test was always about; the raise was only
    a convenient proxy for it.
    """
    calls = []
    monkeypatch.setattr(
        planner_mod, "plan_sheet_assignments", _always_split_planner(calls))
    spec = _spec_flat()
    r = build_project(spec, tmp_path, project_name="flat", engine="sch_gd")
    assert calls, "planner must still run (and split) by default on flat specs"
    assert r["ok"] is True
    assert r["auto_split"]["applied"] is True
    assert len(list(tmp_path.glob("*.kicad_sch"))) > 1, "the split must reach emission"


def test_explicit_same_sheet_real_planner_no_warning(tmp_path):
    """Real (unpatched) planner on the small explicit-sheet fixture: skip is
    reported, nothing overflows, no warnings — and sch_gd emits fine."""
    spec = _spec_explicit_main()
    r = build_project(spec, tmp_path, project_name="afe", engine="sch_gd")
    assert r["ok"] is True
    a = r["auto_split"]
    assert a["applied"] is False
    assert a["skipped_reason"] == "author_explicit_single_sheet"
    assert a["warnings"] == []


def test_default_flat_spec_planner_applied_reported(tmp_path):
    """Real planner, flat spec, default knob: the planner runs and (fitting on
    one sheet here) reports applied=True with a no-split report."""
    spec = _spec_flat()
    r = build_project(spec, tmp_path, project_name="flat")
    assert r["ok"] is True
    a = r["auto_split"]
    assert a["applied"] is True
    assert a["skipped_reason"] is None
    assert a["split_report"] == {"_flat": ["_flat"]}
    assert a["warnings"] == []


def test_auto_split_flat_spec_with_driver_builds_on_default_engine(
        tmp_path, monkeypatch):
    """SR-1085: a flat dict spec carrying net ``driver``/``consumers`` that the
    planner splits must still BUILD on the default engine.

    Before the fix, ``_subset_spec_dict_for_sheet`` splatted the parent net over
    the narrowed node list, so a fragment that did not contain the driving pin
    still claimed the driver; gd_bridge re-parses each sub-spec and R25 rejected
    it — ``build_project`` raised ``ValueError: nets[…] driver … not in net's
    nodes`` and emitted nothing. No engine kwarg here on purpose: the default is
    what users get.
    """
    calls = []
    monkeypatch.setattr(
        planner_mod, "plan_sheet_assignments", _always_split_planner(calls))
    spec = _spec_flat()
    # Put a driver + consumers on the first net with >= 2 nodes so the split is
    # guaranteed to separate them.
    net = next(n for n in spec["nets"] if len(n["nodes"]) >= 2)
    net["driver"] = f"{net['nodes'][0][0]}/{net['nodes'][0][1]}"
    net["consumers"] = [f"{r}/{p}" for (r, p) in net["nodes"][1:]]

    r = build_project(spec, tmp_path, project_name="flat_driver")
    assert calls, "planner must have run"
    assert r["ok"] is True
    assert r["auto_split"]["applied"] is True
    assert len(list(tmp_path.glob("*.kicad_sch"))) > 1, "the split must emit"
