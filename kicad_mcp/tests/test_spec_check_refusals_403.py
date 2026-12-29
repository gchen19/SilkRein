"""#403 point 5 — ``check_spec`` forecasts the schematic stage's refusals with their codes.

One seeded defect per code and its repair; the build of the same spec raises the same code;
an error is only reported where the build cannot get out of it by turning a symbol; a spec
with no pin and no declared motif is not looked at. The symbols are embedded, so only the
op-amp and build tests need KiCad.
"""
from __future__ import annotations

import copy
import shutil
import warnings

import pytest
from silkrein.authoring.authoring import spec_check_refusals
from silkrein.authoring.authoring.spec_check import RULES, SHEET_ONLY_RULES, check_spec
from silkrein.core.sch_build_error import CODES, SchematicBuildError

from kicad_mcp.authoring.project_builder import build_project
from tests.test_sch_pins_405 import _pinned_spec
from tests.test_unit_pins_716 import _KICAD as _OPAMP
from tests.test_unit_pins_716 import _units

_BUILDS = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli")


def _box(name: str) -> str:
    """A 5.08 x 20.32 mm two-pin body: tall at 0 degrees, wide at 90."""
    pins = "".join(
        f'(pin passive line (at 0 {y} {rot}) (length 2.54) '
        f'(name "{n}" (effects (font (size 1.27 1.27)))) '
        f'(number "{n}" (effects (font (size 1.27 1.27)))))'
        for n, y, rot in (("1", 12.7, 270), ("2", -12.7, 90)))
    return (f'(symbol "{name}" (exclude_from_sim no) (in_bom yes) (on_board yes) '
            f'(property "Reference" "X" (at 0 0 0) (effects (font (size 1.27 1.27)))) '
            f'(property "Value" "{name}" (at 0 0 0) (effects (font (size 1.27 1.27)))) '
            f'(symbol "{name}_0_1" (rectangle (start -2.54 10.16) (end 2.54 -10.16) '
            f'(stroke (width 0.254) (type default)) (fill (type none)))) '
            f'(symbol "{name}_1_1" {pins}))')


def _spec(**pins) -> dict:
    """R1-R2 in a loop; ``pins`` is ``{ref: {sch_* keys}}``."""
    return {
        "_lib_symbols": {"T:Box": _box("Box")},
        "parts": [{"ref": r, "value": "10k", "symbol": "T:Box", "footprint": "0603",
                   **pins.get(r, {})} for r in ("R1", "R2")],
        "nets": [{"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
                 {"name": "B", "nodes": [["R1", "2"], ["R2", "2"]]}]}


def _at(x, y, rot=0) -> dict:
    return {"sch_at_mm": [x, y], **({} if rot is None else {"sch_rotation_deg": rot})}


def _motif(motif: str) -> dict:
    """A series R and a shunt C: an RC low-pass, whatever ``motif`` the cluster declares."""
    return {
        "parts": [{"ref": "J1", "value": "IO", "symbol": "Connector_Generic:Conn_01x03",
                   "footprint": "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"},
                  {"ref": "R1", "value": "10k", "symbol": "Device:R", "footprint": "0603"},
                  {"ref": "C1", "value": "100n", "symbol": "Device:C", "footprint": "0603"}],
        "nets": [{"name": "IN", "nodes": [["J1", "1"], ["R1", "1"]]},
                 {"name": "OUT", "nodes": [["R1", "2"], ["C1", "1"], ["J1", "2"]]},
                 {"name": "GND", "nodes": [["C1", "2"], ["J1", "3"]]}],
        "clusters": [{"name": "filter", "parts": ["R1", "C1"], "motif": motif}]}


GOOD = _spec(R1=_at(50.8, 50.8), R2=_at(76.2, 50.8))
SEEDED = {
    "pose_invalid": (_spec(R1=_at(50.0, 50.8), R2=_at(76.2, 50.8)), GOOD, ["R1"]),
    "pose_conflict": (_spec(R1=_at(50.8, 50.8), R2=_at(50.8, 50.8)), GOOD, ["R1", "R2"]),
    "pose_off_sheet": (_spec(R1=_at(-50.8, 50.8), R2=_at(76.2, 50.8)), GOOD, ["R1"]),
    "motif_not_applicable": (_motif("rc_highpass"), _motif("rc_lowpass"), ["C1", "R1"]),
}


def _check(spec) -> dict:
    return check_spec(copy.deepcopy(spec), forecast=False)


def _found(spec, **kw) -> list[dict]:
    got = check_spec(copy.deepcopy(spec), forecast=False, **kw)
    return [f for f in got["findings"] if f["rule"].startswith("schematic.")]


def _build(spec, out) -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return build_project(copy.deepcopy(spec), out_dir=out, project_name="t")


def test_every_rule_here_is_seeded_or_the_doubt():
    mine = {r for r in RULES if r.startswith("schematic.")}
    assert mine == {f"schematic.{c}" for c in SEEDED} | {"schematic.pose_doubtful"}
    assert set(SEEDED) <= set(CODES)
    assert mine <= SHEET_ONLY_RULES


@pytest.mark.parametrize("code", sorted(SEEDED))
def test_the_defect_is_found_with_the_build_code_and_the_repair_clears_it(code):
    defect, repaired, refs = SEEDED[code]
    (f,) = _found(defect)
    assert (f["rule"], f["code"], f["severity"]) == (f"schematic.{code}", code, "error")
    assert f["refs"] == refs
    assert f["detail"]
    assert f["hint"] in f["message"]
    assert _check(defect)["ok"] is False
    assert _found(repaired) == []
    assert _found(defect, schematic=False) == []


@_BUILDS
@pytest.mark.parametrize("code", sorted(SEEDED))
def test_the_build_refuses_the_same_spec_with_the_same_code(tmp_path, code):
    defect, _repaired, refs = SEEDED[code]
    (f,) = _found(defect)
    with pytest.raises(SchematicBuildError) as err:
        _build(defect, tmp_path)
    assert (err.value.code, sorted(err.value.parts)) == (code, refs)
    assert (err.value.detail, err.value.hint) == (f["detail"], f["hint"])
    assert f["sheet"] == (err.value.sheet or "<root>")


def test_a_sheet_that_builds_with_every_part_pinned_has_no_finding():
    """The spec ``test_sch_pins_405`` builds with all four parts kept on their pins."""
    assert _found(_pinned_spec()) == []


def test_an_unusable_value_is_pose_invalid_not_a_parse_error():
    got = _check(_spec(R1={"sch_at_mm": [1, "x"]}))
    (f,) = got["findings"]
    assert (f["rule"], f["code"], f["refs"]) == ("schematic.pose_invalid", "pose_invalid", ["R1"])
    assert got["ok"] is False


def test_every_overlapping_pair_and_every_code_is_reported_at_once():
    spec = _spec(R1=_at(-50.8, 50.0), R2=_at(-50.8, 50.0))
    assert sorted(f["code"] for f in _found(spec)) == [
        "pose_conflict", "pose_invalid", "pose_off_sheet", "pose_off_sheet"]


def test_an_overlap_the_engine_can_turn_out_of_is_a_doubt_not_an_error():
    """The bodies are 5.08 x 20.32 mm. 15.24 mm apart in y they overlap upright and clear
    when both lie down, and only a pin without ``sch_rotation_deg`` may be turned."""
    free = _spec(R1=_at(50.8, 50.8, None), R2=_at(50.8, 66.04, None))
    (f,) = _found(free)
    assert (f["rule"], f["severity"], f["code"]) == (
        "schematic.pose_doubtful", "warning", "pose_conflict")
    assert "R1, R2" in f["message"]
    assert _check(free)["ok"] is True
    held = _spec(R1=_at(50.8, 50.8), R2=_at(50.8, 66.04))
    assert [f["rule"] for f in _found(held)] == ["schematic.pose_conflict"]
    # On one point no rotation helps.
    stacked = _spec(R1=_at(50.8, 50.8, None), R2=_at(50.8, 50.8, None))
    assert [f["rule"] for f in _found(stacked)] == ["schematic.pose_conflict"]


def test_each_planned_sheet_is_judged_on_its_own():
    """The same point on two sheets is no conflict; a defect names its sheet."""
    spec = _spec(R1=_at(50.8, 50.8), R2=_at(50.8, 50.8))
    for p, sheet in zip(spec["parts"], ("a", "b"), strict=True):
        p["sheet"] = sheet
    assert _found(spec) == []
    spec["parts"][1]["sch_at_mm"] = [50.8, 50.0]
    (f,) = _found(spec)
    assert (f["code"], f["sheet"], f["refs"]) == ("pose_invalid", "b", ["R2"])


def test_pins_are_not_judged_when_the_sheets_cannot_be_planned():
    """R1 on sheet a and R2 on sheet b share a point, which is no conflict. The planner
    refuses the split U1, and judging its unplanned parts as one sheet would say it is."""
    spec = _spec(R1=_at(50.8, 50.8), R2=_at(50.8, 50.8))
    for p, sheet in zip(spec["parts"], ("a", "b"), strict=True):
        p["sheet"] = sheet
    spec["parts"] += [{"ref": "U1", "unit": unit, "value": "X", "symbol": "T:Box",
                       "footprint": "0603", "sheet": sheet} for unit, sheet in ((1, "a"), (2, "b"))]
    got = _check(spec)
    assert "U1 spans" in got["sheet_plan_error"]
    assert [f["code"] for f in got["findings"] if f["severity"] == "error"] == ["sheet_plan"]


@_OPAMP
def test_two_gates_on_one_point_conflict_and_a_supply_unit_on_a_gate_does_not():
    here = ([101.6, 63.5], 0)
    (f,) = _found(_units({1: here, 2: here}))
    assert (f["code"], f["refs"]) == ("pose_conflict", ["U1"])
    assert set(f["detail"]["asked"]) == {"U1#u1", "U1#u2"}
    assert _found(_units({1: here, 3: here})) == []


def test_a_part_with_only_a_schematic_pose_is_not_called_unposed():
    rules = {f["rule"] for f in _check(GOOD)["findings"]}
    assert "poses.no_at_mm" not in rules
    (f,) = [f for f in _check(_spec(R1=_at(50.8, 50.8)))["findings"]
            if f["rule"] == "poses.no_at_mm"]
    assert f["refs"] == ["R2"]


def test_at_mm_under_a_pin_is_no_body_overlap():
    """``at_mm`` is the board's when ``sch_at_mm`` poses the symbol."""
    near = {"R1": {"at_mm": [50.8, 50.8]}, "R2": {"at_mm": [52.07, 50.8]}}
    assert "poses.body_overlap" in {f["rule"] for f in _check(_spec(**near))["findings"]}
    near["R1"].update(_at(50.8, 50.8))
    near["R2"].update(_at(76.2, 50.8))
    assert "poses.body_overlap" not in {f["rule"] for f in _check(_spec(**near))["findings"]}


def test_a_spec_with_neither_pin_nor_motif_is_not_looked_at(monkeypatch):
    def boom(*_a):
        pytest.fail("prepared a sheet that has nothing to forecast")
    monkeypatch.setattr(spec_check_refusals, "_pages", boom)
    assert spec_check_refusals.refusal_rows(_spec(), None) == []


def test_a_sheet_that_cannot_be_prepared_says_so(monkeypatch):
    from silkrein.authoring.authoring import spec_check_motifs

    def boom(_spec):
        why = "no catalog"
        raise RuntimeError(why)
    monkeypatch.setattr(spec_check_motifs, "_prepare", boom)
    found = _check(SEEDED["pose_invalid"][0])["findings"]
    assert "schematic.pose_invalid" in {f["rule"] for f in found}      # the grid needs none
    assert any(f["rule"] == "poses.symbol_unresolved" and "no catalog" in f["message"]
               for f in found)
