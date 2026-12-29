"""The antenna gate gives a via barrel its width, not one mesh edge (#945).

The measured cases are in design/dual_band_antenna_924.md."""
from __future__ import annotations

import hashlib

import numpy as np
import pytest
from silkrein.em.openems import mesh as mesh_mod

pytest.importorskip("CSXCAD")

R = 0.175                                # a 0.3 mm drill and its plating
VIA = (5.0, 7.0, R, 0.3)                 # its barrel and its pad


def _csx(lines_x, lines_y, radius=R):
    from CSXCAD import ContinuousStructure
    csx = ContinuousStructure()
    metal = csx.AddMetal("via")
    metal.AddCylinder([*VIA[:2], 0.0], [*VIA[:2], 1.6], radius, priority=5)
    metal.AddCylinder([*VIA[:2], 1.6], [*VIA[:2], 1.63], 0.3, priority=5)      # its land
    metal.AddCylinder([9.0, 9.0, 0.0], [9.0, 9.0, 1.6], R, priority=5)         # another part
    mesh = csx.GetGrid()
    mesh.AddLine("x", [VIA[0] + v for v in lines_x])
    mesh.AddLine("y", [VIA[1] + v for v in lines_y])
    return csx, mesh


def _edges_inside(csx, mesh):
    r = csx.GetAllPrimitives()[0].GetRadius()
    x, y = (np.asarray(mesh.GetLines(a)) for a in "xy")
    return int(np.count_nonzero((x[:, None] - VIA[0]) ** 2 + (y - VIA[1]) ** 2 < r * r))


@pytest.mark.parametrize("off", [0.0, 0.023])
def test_the_lines_on_the_barrels_faces_are_inside_it(off):
    at = [-0.5, -0.3, -R, off, R, 0.3, 0.5]               # the gate's own mesh round a via
    csx, mesh = _csx(at, at)
    before = [list(mesh.GetLines(a)) for a in "xy"]
    assert not off or _edges_inside(csx, mesh) == 1       # at 0 the face lines are on the rim
    assert mesh_mod.widen_vias(csx, mesh, [VIA]) == []
    assert _edges_inside(csx, mesh) == 5
    assert [list(mesh.GetLines(a)) for a in "xy"] == before
    assert [round(p.GetRadius(), 4) for p in csx.GetAllPrimitives()] == [0.1925, 0.3, R]


def test_a_barrel_still_one_line_wide_is_counted():
    csx, mesh = _csx([-0.6, 0.0, 0.6], [-0.6, 0.0, 0.6])
    assert mesh_mod.widen_vias(csx, mesh, [VIA]) == [[5.0, 7.0]]


def test_a_barrel_that_could_not_grow_unharmed_is_left_and_counted():
    """A ring of 0.05 mm on a 0.3 mm barrel would own no cell beside the larger barrel."""
    at = [-0.3, -R, 0.02, R, 0.3]
    csx, mesh = _csx(at, at)
    assert mesh_mod.widen_vias(csx, mesh, [(*VIA[:3], 0.2)]) == [[5.0, 7.0]]
    assert csx.GetAllPrimitives()[0].GetRadius() == pytest.approx(R)


def test_a_barrel_several_lines_wide_is_left_alone():
    at = [-0.3, -R, -0.05, 0.05, R, 0.3]
    csx, mesh = _csx(at, at)
    assert mesh_mod.widen_vias(csx, mesh, [VIA]) == []
    assert csx.GetAllPrimitives()[0].GetRadius() == pytest.approx(R)


@pytest.mark.openems
@pytest.mark.parametrize(("size", "drill", "thin"), [(0.6, 0.3, 0), (0.3, 0.2, 1), (0.5, 0.4, 0)])
def test_the_engine_drops_no_pad_beside_a_wider_barrel(tmp_path, size, drill, thin):
    pytest.importorskip("openEMS")
    from .test_openems_tht_pads_659 import _board, _pad, _pour, _unused
    (tmp_path / "sim").mkdir()
    model, unused = _unused(tmp_path, _board(
        tmp_path, _pad(at=(5, 6)), _pour("B.Cu", filled=True),
        '(segment (start 5 6) (end 14 6) (width 0.5) (layer "F.Cu") (net 1))',
        f'(via (at 15.2 3.1) (size {size}) (drill {drill}) (layers "F.Cu" "B.Cu") (net 1))'),
        {"at": [7.0, 6.0], "width_mm": 0.5, "axis": "x"}, resolution_mm=0.3,
        min_gap_mm=0.1)                                     # the gate's mesh
    assert unused == [] and len(model.vias_mm) == 1 and len(model.via_barrels_mm) == 2
    assert sum("thin wire, at (" in w for w in model.warnings) == thin


@pytest.mark.parametrize(("pin", "cell", "said"), [(True, 1.5, True), (False, 1.5, False),
                                                    (True, 0.3, False)])
def test_the_run_says_which_vias_are_thin(monkeypatch, pin, cell, said):
    from types import SimpleNamespace

    from silkrein.em.openems import run_ports
    at = [-cell, 0.0, cell] if cell > 1 else [-0.3, -R, 0.0, R, 0.3]
    csx, mesh = _csx(at, at)
    for name, got in (("_ensure_port_mesh_lines", {"added": {}, "moved": {}}),
                      ("_note_edges_off_line", None), ("_grade_absorber", None)):
        monkeypatch.setattr(run_ports, name, lambda *_a, _got=got, **_k: _got)
    model = SimpleNamespace(csx=csx, via_barrels_mm=[VIA[:3]], vias_mm=[VIA],
                            warnings=[])
    summary = {}
    run_ports._finish_mesh(mesh, model, [], 0.3, "PML_8", summary, {}, pin)
    assert any("thin wire, at (" in w for w in model.warnings) is said
    # a gate's record always has the row, so that one without it is known to be older
    assert ("vias" in summary) is pin
    if pin:
        assert summary["vias"]["one_line_wide"] == ([[5.0, 7.0]] if said else [])


@pytest.mark.parametrize(("vias", "says"), [
    ({"one_line_wide": []}, None), ({"one_line_wide": [[1, 2.5]]}, "thin wire, at (1, 2.5):"),
    ({"one_line_wide": [[i, 0] for i in range(6)]}, "(3, 0) and 2 more:"),
    (None, "recorded when the gate solved each via as a thin wire")])
def test_a_verdict_carries_its_vias_to_the_fab_check(tmp_path, vias, says):
    from silkrein.em.openems.antenna_gate import (
        RECIPE_DEFAULTS,
        check_antenna_verdicts,
        write_verdict_sidecar,
    )
    from silkrein.em.openems.gate_vias import notes
    pcb = tmp_path / "a.kicad_pcb"
    pcb.write_text('(kicad_pcb (via (at 1 2.5) (size 0.6) (drill 0.3)))')
    report = {"antenna_ref": "AE1", "f0_hz": 2.44e9, "passed": True, "match_warnings": [],
              "pcb_sha256": hashlib.sha256(pcb.read_bytes()).hexdigest(),
              "loss_model": {k: RECIPE_DEFAULTS[k] for k in ("copper_conductivity_s_per_m",)},
              "mesh": {"lines": {}, **({"vias": vias} if vias else {})}}
    write_verdict_sidecar(pcb, report)
    said = check_antenna_verdicts(pcb, [{"ref": "AE1", "f0_hz": 2.44e9}])["warnings"]
    assert notes(report, pcb) == [w.removeprefix("antenna AE1: ") for w in said
                                  if "thin wire" in w]
    assert [says in w for w in said if "thin wire" in w] == ([True] if says else [])


def test_no_old_via_note_without_a_solve_or_a_via(tmp_path):
    from silkrein.em.openems.gate_vias import notes
    pcb = tmp_path / "a.kicad_pcb"
    pcb.write_text("(kicad_pcb (zone (keepout (vias allowed))))")
    assert notes({"mesh": {"lines": {}}}, pcb) == [] == notes({"mesh": None}, pcb)
