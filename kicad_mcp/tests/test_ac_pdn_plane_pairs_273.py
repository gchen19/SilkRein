"""#273 — plane capacitance is the rail / return overlap over that pair's gap.

It was the rail pour's whole area over the thinnest dielectric in the stack, one
pair only. The boards here are hand-computable parallel plates: ``C = ε0·εr·A/d``
per pair of facing layers, pairs in parallel.
"""
from __future__ import annotations

import math
from pathlib import Path

import pytest

from kicad_mcp.analysis.ac_pdn import analyze_ac_pdn, plane_spreading_inductance

_EPS0 = 8.8541878128e-12
_RUN = {"v_ripple_v": 0.05, "i_transient_a": 1.0}
_NETS = {"+3V3": 1, "GND": 2, "+5V": 3}
_FULL = [(10, 10), (50, 10), (50, 40), (10, 40)]          # 40 x 30 mm = 1200 mm²
_HALF = [(10, 10), (30, 10), (30, 40), (10, 40)]          # its left half


def _pts(poly) -> str:
    return " ".join(f"(xy {x} {y})" for x, y in poly)


def _board(path: Path, pours, *, gaps=((0.1, 4.5), (1.2, 4.0), (0.1, 4.5)),
           filled: bool = True) -> Path:
    """4-layer board with the given ``(net, layer, polygon)`` pours, one 100 nF
    cap C1 with its +3V3 pad at (20, 20), and ``gaps`` = (mm, εr) per dielectric."""
    cu = ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    stack = []
    for i, name in enumerate(cu):
        stack.append(f'(layer "{name}" (type "copper") (thickness 0.035))')
        if i < 3:
            d, er = gaps[i]
            stack.append(f'(layer "dielectric {i + 1}" (type "core") (thickness {d}) '
                         f'(material "FR4") (epsilon_r {er}))')
    zones = [
        f'(zone (net {_NETS[net]}) (net_name "{net}") (layer "{layer}") '
        f'(polygon (pts {_pts(poly)}))'
        + (f' (filled_polygon (layer "{layer}") (pts {_pts(poly)}))' if filled else "")
        + ")"
        for net, layer, poly in pours]
    path.write_text("\n".join([
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))',
        '(layers (0 "F.Cu" signal) (1 "In1.Cu" power) (2 "In2.Cu" power) (31 "B.Cu" signal))',
        "(setup (stackup", *stack, "))", '(net 0 "")',
        *(f'(net {i} "{n}")' for n, i in _NETS.items()),
        '(footprint "Capacitor_SMD:C_0402_1005Metric" (layer "F.Cu") (at 20.5 20)',
        '(property "Reference" "C1" (at 0 0 0)) (property "Value" "100nF" (at 0 0 0))',
        '(pad "1" smd rect (at -0.5 0) (size 0.6 0.6) (layers "F.Cu") (net 1 "+3V3"))',
        '(pad "2" smd rect (at 0.5 0) (size 0.6 0.6) (layers "F.Cu") (net 2 "GND")))',
        *zones, ")"]) + "\n")
    return path


def _plate(area_mm2: float, eps_r: float, d_mm: float) -> float:
    return _EPS0 * eps_r * area_mm2 * 1e-6 / (d_mm * 1e-3)


def _run(tmp_path, pours, **kw) -> dict:
    run = {k: kw.pop(k) for k in ("load_at_mm",) if k in kw}
    res = analyze_ac_pdn(_board(tmp_path / "b.kicad_pcb", pours, **kw), "+3V3",
                         **_RUN, **run)
    assert res["ok"], res
    return res


def test_half_covered_pour_has_half_the_capacitance(tmp_path):
    """Done-when 1: a 40 × 30 mm pour over a GND plane covering half of it."""
    full = _run(tmp_path, [("+3V3", "In1.Cu", _FULL), ("GND", "F.Cu", _FULL)])
    half = _run(tmp_path, [("+3V3", "In1.Cu", _FULL), ("GND", "F.Cu", _HALF)])
    c_full = full["branches"]["plane_cap_f"]
    assert c_full == pytest.approx(_plate(1200, 4.5, 0.1), rel=1e-9)
    assert half["branches"]["plane_cap_f"] == pytest.approx(c_full / 2, rel=1e-9)
    (pair,) = half["plane_pairs"]
    assert pair["layers"] == ["In1.Cu", "F.Cu"]
    assert pair["overlap_mm2"] == pytest.approx(600.0)
    assert half["plane_area_mm2"] == pytest.approx(1200.0)
    assert half["plane_overlap_mm2"] == pytest.approx(600.0)


def test_rail_on_two_layers_reports_two_pairs_in_parallel(tmp_path):
    """Done-when 2: rail on In1 and In2, GND on F.Cu and B.Cu. The two rail
    layers face each other across the core, which adds nothing."""
    res = _run(tmp_path, [
        ("+3V3", "In1.Cu", _FULL), ("+3V3", "In2.Cu", _HALF),
        ("GND", "F.Cu", _FULL), ("GND", "B.Cu", _FULL)],
        gaps=((0.1, 4.5), (1.2, 4.0), (0.2, 3.5)))
    near = [p for p in res["plane_pairs"] if p["gap_mm"] < 1.0]
    assert [(p["layers"], p["gap_mm"], p["eps_r"]) for p in near] == [
        (["In1.Cu", "F.Cu"], 0.1, 4.5), (["In2.Cu", "B.Cu"], 0.2, 3.5)]
    # In1's right half sees B.Cu past the half-width In2 pour: a third, far pair.
    (far,) = [p for p in res["plane_pairs"] if p["gap_mm"] >= 1.0]
    assert far["layers"] == ["In1.Cu", "B.Cu"] and far["overlap_mm2"] == pytest.approx(600)
    assert far["gap_mm"] == pytest.approx(1.2 + 0.035 + 0.2)
    eps = 1.4 / (1.2 / 4.0 + 0.2 / 3.5)                  # two dielectrics in series
    assert far["eps_r"] == pytest.approx(eps, rel=1e-4)
    want = (_plate(1200, 4.5, 0.1) + _plate(600, 3.5, 0.2) + _plate(600, eps, 1.435))
    assert res["branches"]["plane_cap_f"] == pytest.approx(want, rel=1e-6)


def test_congruent_two_layer_rail_reports_exactly_two_pairs(tmp_path):
    res = _run(tmp_path, [
        ("+3V3", "In1.Cu", _FULL), ("+3V3", "In2.Cu", _FULL),
        ("GND", "F.Cu", _FULL), ("GND", "B.Cu", _FULL)])
    assert [p["layers"] for p in res["plane_pairs"]] == [
        ["In1.Cu", "F.Cu"], ["In2.Cu", "B.Cu"]]
    assert res["branches"]["plane_cap_f"] == pytest.approx(2 * _plate(1200, 4.5, 0.1))


def test_the_pairs_own_gap_drives_c_cavity_and_spreading(tmp_path):
    """The issue's comment: a rail on In2 next to a 1.2 mm core read the 0.1 mm
    prepreg's gap, 12 × too much capacitance and the cavity of the wrong εr."""
    res = _run(tmp_path, [("+3V3", "In2.Cu", _FULL), ("GND", "In1.Cu", _FULL)],
               load_at_mm=(40.0, 20.0))
    assert res["branches"]["plane_cap_f"] == pytest.approx(_plate(1200, 4.0, 1.2))
    cav = res["plane_cavity"]
    assert (cav["gap_mm"], cav["eps_r"]) == (pytest.approx(1.2), pytest.approx(4.0))
    assert cav["f10_hz"] == pytest.approx(299_792_458.0 / (2 * 2.0 * 0.040), rel=1e-6)
    cap = res["branches"]["caps"][0]
    assert cap["load_sep_mm"] == pytest.approx(20.0)
    assert cap["spreading_l_h"] == pytest.approx(plane_spreading_inductance(20.0, 1.2))


def test_another_nets_plane_blocks_the_pair(tmp_path):
    res = _run(tmp_path, [("+3V3", "In2.Cu", _FULL), ("+5V", "In1.Cu", _HALF),
                          ("GND", "F.Cu", _FULL)])
    (pair,) = res["plane_pairs"]
    assert pair["layers"] == ["In2.Cu", "F.Cu"]
    assert pair["overlap_mm2"] == pytest.approx(600.0)


def test_rail_facing_no_return_pour_warns(tmp_path):
    res = _run(tmp_path, [("+3V3", "In1.Cu", _FULL)])
    assert res["plane_pairs"] == [] and res["branches"]["plane_cap_f"] is None
    assert res["plane_cavity"] is None
    assert any("no return-net pour faces" in w for w in res["warnings"])


def test_unfilled_return_pour_is_flagged(tmp_path):
    res = _run(tmp_path, [("+3V3", "In1.Cu", _FULL), ("GND", "F.Cu", _FULL)],
               filled=False)
    assert res["plane_copper_basis"] == "outline"
    assert any("upper bound" in w for w in res["warnings"])


def test_overlap_of_circles_holes_and_crossing_edges(tmp_path):
    """Overlap area against closed forms: two offset circles (a lens), and a
    diamond over a square whose edges cross inside slabs."""
    n, r, d = 720, 10.0, 8.0
    def circle(cx):
        return [(cx + r * math.cos(2 * math.pi * k / n),
                 25 + r * math.sin(2 * math.pi * k / n)) for k in range(n)]
    res = _run(tmp_path, [("+3V3", "In1.Cu", circle(25)), ("GND", "F.Cu", circle(25 + d))])
    lens = 2 * r * r * math.acos(d / (2 * r)) - d / 2 * math.sqrt(4 * r * r - d * d)
    assert res["plane_overlap_mm2"] == pytest.approx(lens, rel=1e-4)

    diamond = [(30, 15), (40, 25), (30, 35), (20, 25)]
    square = [(23, 18), (37, 18), (37, 32), (23, 32)]      # cuts all four corners
    res = _run(tmp_path, [("+3V3", "In1.Cu", diamond), ("GND", "F.Cu", square)])
    assert res["plane_overlap_mm2"] == pytest.approx(200 - 4 * 9, rel=1e-4)

    # A hole joined to the outline by KiCad's zero-width slit stays a hole, and
    # overlapping pours of one net count once.
    holed = [(10, 10), (20, 10), (20, 20), (20, 30), (30, 30), (30, 20), (20, 20),
             (20, 10), (50, 10), (50, 40), (10, 40)]
    res = _run(tmp_path, [("+3V3", "In1.Cu", holed), ("+3V3", "In1.Cu", _HALF),
                          ("GND", "F.Cu", _FULL)])
    assert res["plane_overlap_mm2"] == pytest.approx(1200.0)
    res = _run(tmp_path, [("+3V3", "In1.Cu", _FULL), ("GND", "F.Cu", holed)])
    assert res["plane_overlap_mm2"] == pytest.approx(1100.0)
