"""#666 — a clearance under its neighbours' is no lost copper."""
from __future__ import annotations

from collections import Counter

import numpy as np
import pytest
from silkrein.em.openems import antenna_estimate as est
from silkrein.em.openems import export_stages as stages
from silkrein.em.openems.clearance_cuts import draw_cuts
from silkrein.em.openems.health import SLIVER_PREFIX, parse_engine_log
from silkrein.em.openems.primitive_cover import Pile, Prim, inside, needed

from tests.test_openems_tht_pads_659 import _board, _pour, _unused

NET = '(net 1 "SIG")'


def _chip(n=7, pitch=0.4, size=(0.25, 0.8), at=(6.0, 6.0)):
    """Pads of net 1 along two sides that meet in a corner, closer than their clearance.
    Every second one comes last in the file: then both its neighbours have its cells."""
    row = [(i * pitch, 0.0, *size) for i in range(n)]
    column = [(-0.7, 0.7 + i * pitch, *size[::-1]) for i in range(n)]
    pads = "".join(f'(pad "{k}" smd rect (at {x} {y}) (size {w} {h}) (layers "F.Cu") {NET})'
                   for k, (x, y, w, h) in enumerate(
                       [*row[::2], *column[::2], *row[1::2], *column[1::2]]))
    return (f'(footprint "t:Q" (layer "F.Cu") (at {at[0]} {at[1]}) '
            f'(property "Reference" "U1" (at 0 0) (layer "F.SilkS")) {pads})')


def _vias(n=5, pitch=0.7):
    sites = sorted(((i, k) for i in range(n) for k in range(n)), key=lambda t: sum(t) % 2)
    return "".join(f'(via (at {5 + i * pitch} {4 + k * pitch}) (size 0.5) (drill 0.3) '
                   '(layers "F.Cu" "B.Cu") (net 1))' for i, k in sites)


def _record(pcb):
    """The recorder's primitives, tracks to vias, and what waited in ``b.cuts``."""
    inputs = stages._export_inputs(pcb, region_mm=None, margin_mm=0.0, pour_geometry="auto",
                                   warnings=[])
    rec = est._Recorder()
    b = stages._CsxBuilder(
        csx=rec, np=np, layer_z=inputs.layer_z, net_names=inputs.pcb["net_names"],
        zones=inputs.pcb["zones"], fill_mode=inputs.fill_mode, region_mm=None,
        metal_prio=stages._PRIO_VIA, lossy_copper=False, copper_conductivity_s_per_m=None,
        layer_t_mm={}, net_fallback_clearance_mm=inputs.net_fallback_clearance_mm)
    stages._add_substrate(b, inputs.dielectrics, stages._resolve_loss(
        copper_conductivity_s_per_m=None, loss_tangent="stackup", stackup=inputs.stackup,
        dielectric_model="constant_kappa", f_eval_hz=2e9, df_band_hz=None, n_poles=8),
        inputs.bbox, f_eval_hz=2e9, n_poles=8)
    stages._draw_tracks(b, inputs.pcb["tracks"])
    stages._draw_pads(b, inputs.pcb, True)
    stages._draw_pours(b)
    stages._draw_vias(b, inputs.pcb, inputs.fallback_clearance_mm)
    waiting, before = list(b.cuts), len(rec.prims)
    draw_cuts(b)
    assert not b.cuts
    return waiting, rec.prims[before:]


def _outline(p):
    if p["shape"] == "cylinder":
        a = np.linspace(0, 2 * np.pi, 48, endpoint=False)
        return list(zip(p["at"][0] + p["r"] * np.cos(a), p["at"][1] + p["r"] * np.sin(a),
                        strict=True))
    return p["pts"]


@pytest.mark.parametrize("what", [_chip, _vias])
def test_every_clearance_is_drawn_and_the_covered_ones_apart(tmp_path, what):
    pours = [_pour(ly, clearance=0.5) for ly in ("F.Cu", "B.Cu")]
    waiting, drawn = _record(_board(tmp_path, what(), *pours))
    assert len(drawn) == len(waiting) > 10
    kinds = Counter((p["name"].startswith(SLIVER_PREFIX), p["priority"]) for p in drawn)
    assert set(kinds) == {(False, stages._PRIO_ANTIPAD), (True, stages._PRIO_ANTIPAD - 1)}
    # one material, and what is on its own reaches as far as all of it together
    assert len({(p["eps_r"], p["sigma"]) for p in drawn}) == 1
    x, y = np.meshgrid(np.arange(4, 10, 0.05) + 0.013, np.arange(2, 11, 0.05) + 0.017)
    for z in {p["z"] for p in drawn}:
        flat = [p for p in drawn if p["z"] == z]
        every = np.any([inside(_outline(p), x, y) for p in flat], axis=0)
        kept = np.any([inside(_outline(p), x, y) for p in flat
                       if p["priority"] == stages._PRIO_ANTIPAD], axis=0)
        assert every.sum() > 1000 and (every & ~kept).sum() <= 0.002 * every.sum()


def test_clearances_apart_are_all_needed_and_a_filled_board_has_none(tmp_path):
    chip = _chip(n=3, pitch=1.4)
    # six pads and the board's one track
    _, drawn = _record(_board(tmp_path, chip, _pour("F.Cu", clearance=0.1)))
    assert len(drawn) == 6 + 1 and {p["priority"] for p in drawn} == {stages._PRIO_ANTIPAD}
    waiting, drawn = _record(_board(tmp_path, chip, _pour(
        "F.Cu", clearance=0.1, filled=True, box=(0, 0, 3, 3))))
    assert waiting == drawn == []


def test_the_gate_does_not_hear_of_a_covered_clearance():
    log = "Unused primitive (type: {}) detected in property: {}!\n"
    dropped = parse_engine_log(log.format("LinPoly", SLIVER_PREFIX + "0")
                               + log.format("LinPoly", "metal_SIG"))["dropped_primitives"]
    assert dropped == ["metal_SIG (LinPoly)"]


def test_a_diagonal_bus_is_held_against_its_neighbours_only(monkeypatch):
    """Every track is in the box of every other: 160 of them took a minute."""
    def strip(i, half):
        a, b, h = i * 0.5657, 40.0, half / 2 ** 0.5
        return Prim(20, 0.0, 1.0, [(a - h, h), (a + h, -h), (a + b + h, b - h), (a + b - h, b + h)])
    wide, asked = [strip(i, 0.3) for i in range(0, 40, 2)], []
    thin = [strip(i, 0.1) for i in range(40)]
    held = Pile._holds
    monkeypatch.setattr(Pile, "_holds", lambda pile, at, near: (
        asked.append(len(near)), held(pile, at, near))[1])
    assert needed([*wide, *thin], []) == [True] * 20 + [i % 2 == 1 for i in range(40)]
    assert asked and max(asked) <= 4


@pytest.mark.openems
@pytest.mark.parametrize("clearance", [0.2, 0.3, 0.5])
@pytest.mark.parametrize("what", [_chip, _vias])
def test_the_engine_finds_nothing_lost(tmp_path, what, clearance):
    pcb = _board(tmp_path, what(), _pour("F.Cu", clearance=clearance),
                 _pour("B.Cu", clearance=clearance),
                 '(segment (start 2 2) (end 2 10) (width 0.5) (layer "F.Cu") (net 1))')
    _, lost = _unused(tmp_path, pcb, {"at": [2.0, 6.0], "width_mm": 0.5, "axis": "x"},
                      resolution_mm=0.3)
    assert lost == []
