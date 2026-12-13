"""SR-3029 — a via's annular pad inside the copper it lands on.

A PEC gate (``copper_conductivity_s_per_m=None``) of an emitted IFA board was
refused on ``rig``: the short via's F.Cu pad lies wholly inside the short
stub's square, both at the same priority, so openEMS gave every cell to the
square and reported the pad unused. A match's GND via inside the shunt part's own pad is
the same case (LoRa board); which of the two copies wins the tie moves with the
primitive count. Measured on the SR-1345 915 MHz fold at
0.78 and 0.6 mm by leaving out one primitive at a time: without the F.Cu pad
(or without the square) the warning goes, without the B.Cu pad or the barrel
it stays. Not drawing the pad leaves every FDTD operator coefficient equal.

The check must still refuse a real drop, so nothing is excused in the gate and
the exporter only skips a pad whose cover certainly owns its cells.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from kicad_mcp.openems import export_stages
from kicad_mcp.openems.antenna_gate import _RIG_REASON_MARKS, _dropped_copper
from kicad_mcp.openems.export_geometry import _disc_inside_polygon
from tests.conftest import requires_openems_bindings

requires_openems = requires_openems_bindings

BOARD = Path(__file__).parent / "fixtures" / "openems_2624" / "wifi5_matched.kicad_pcb"
SHORT_VIA = "(via (at 1.5 29.5) (size 1.0) (drill 0.3)"
SHUNT_VIA = "(via (at 5.223645 15.9) (size 0.6) (drill 0.3)"   # in the shunt's GND pad
PORT = {"at": [3.41, 20.0], "width_mm": 1.827, "axis": "y"}


def _export(board=BOARD, **kw):
    from kicad_mcp.openems import export_to_csxcad
    return export_to_csxcad(board, draw_pads=True,
                            **{"honor_copper_keepouts": True, **kw})


def _edited(tmp_path, old_via, new_via):
    text = BOARD.read_text()
    assert text.count(old_via) == 1
    out = tmp_path / BOARD.name
    out.write_text(text.replace(old_via, new_via))
    return out


def _cylinders(model):
    """``(z span in mm, diameter)`` of every metal cylinder in the model."""
    out = []
    for prop in model.csx.GetAllProperties():
        if prop.GetName().startswith("metal_"):
            for q in prop.GetAllPrimitives():
                if q.GetTypeName() == "Cylinder":
                    lo, hi = q.GetBoundBox()
                    out.append((hi[2] - lo[2], hi[0] - lo[0]))
    return out


def _barrels(model):
    """Full-height via barrels (the pads are one copper layer thick)."""
    return [c for c in _cylinders(model) if c[0] > 0.1]


def _unused(tmp_path, board, port, *, resolution_mm, min_gap_mm=None):
    """Build the engine's operator (no timesteps) and return its health."""
    from kicad_mcp.openems.health import _redirect_fds_to, engine_call
    from kicad_mcp.openems.run_ports import _prepare_sim
    prep = _prepare_sim(
        board, [port], signal_layer="F.Cu", ref_layer="B.Cu", driven_port=0,
        f_max_hz=8e9, lambda_frac=50, resolution_mm=resolution_mm,
        air_margin_mm=8.0, boundary="MUR", end_criteria=1e-4, nr_timesteps=100,
        mesh_override=None, mesh_keep=None, min_gap_mm=min_gap_mm,
        max_cells=12_000_000, region_mm=None, draw_pads=True,
        stitch_crop_nets=None, honor_copper_keepouts=True)
    assert prep["ok"], prep
    sim = tmp_path / "sim"
    sim.mkdir(exist_ok=True)
    log = sim / "setup.log"
    with _redirect_fds_to(log):
        engine_call(prep["fdtd"], sim, log_path=log, setup_only=True)
    return re.findall(r"Unused primitive \(type: (\w+)\) detected in property: (\S+?)!",
                      log.read_text(errors="replace"))


# --- the containment test ----------------------------------------------------

def test_a_disc_tangent_to_the_square_is_inside_it():
    square = ([1.0, 1.6, 1.6, 1.0], [59.4, 59.4, 60.0, 60.0])
    assert _disc_inside_polygon(1.3, 59.7, 0.3, *square)          # the SR-1345 short via
    assert not _disc_inside_polygon(1.3, 59.7, 0.301, *square)
    assert not _disc_inside_polygon(1.31, 59.7, 0.3, *square)
    assert not _disc_inside_polygon(5.0, 59.7, 0.3, *square)      # far outside
    assert not _disc_inside_polygon(1.3, 59.7, 0.3, [1.0, 1.6], [59.4, 60.0])


def test_a_disc_over_a_slot_is_not_inside():
    u = ([0, 10, 10, 6, 6, 4, 4, 0], [0, 0, 10, 10, 2, 2, 10, 10])
    assert not _disc_inside_polygon(5, 1.5, 1.0, *u)   # centre is copper, the slot is not
    assert _disc_inside_polygon(2, 6, 2.0, *u)


# --- what the exporter draws -------------------------------------------------

@requires_openems
def test_the_covered_pads_are_not_drawn_and_everything_else_stays(monkeypatch):
    m = _export()
    s = m.summary
    assert (s["vias"], s["via_pads"], s["via_pads_covered"]) == (2, 2, 2)
    assert len(_barrels(m)) == 2, "a barrel is never skipped"
    # the covered pads' edges are still mesh lines: the grid does not move
    monkeypatch.setattr(export_stages, "_via_pad_is_covered", lambda *a: False)
    before = _export()
    assert before.summary["via_pads"] == 4
    assert (m.metal_edges_x, m.metal_edges_y) == (before.metal_edges_x, before.metal_edges_y)
    assert len(_cylinders(before)) == len(_cylinders(m)) + 2


@requires_openems
@pytest.mark.parametrize("kw", [
    {"copper_conductivity_s_per_m": 5.8e7},   # 2-D sheets: a PEC pad is not redundant
    {"honor_copper_keepouts": False},         # the pad outranks the copper around it
])
def test_a_pad_that_owns_its_cells_is_still_drawn(kw):
    s = _export(**kw).summary
    assert (s["via_pads"], s["via_pads_covered"]) == (4, 0)


@requires_openems
@pytest.mark.parametrize("old, new", [
    (SHORT_VIA, SHORT_VIA.replace("(size 1.0)", "(size 1.2)")),            # past the square
    (SHORT_VIA, SHORT_VIA.replace("(at 1.5 29.5)", "(at 1.7 29.5)")),      # shifted off it
    (SHORT_VIA, SHORT_VIA.replace("(at 1.5 29.5)", "(at 1.5 28.4)")),      # only touches it
    (SHUNT_VIA, SHUNT_VIA.replace("(size 0.6)", "(size 0.8)")),            # past the SMD pad
    (SHUNT_VIA, SHUNT_VIA.replace("5.223645 15.9", "5.423645 15.9")),      # shifted off it
])
def test_a_pad_that_carries_the_connection_is_drawn(tmp_path, old, new):
    m = _export(_edited(tmp_path, old, new))
    assert (m.summary["via_pads"], m.summary["via_pads_covered"]) == (3, 1)
    assert len(_barrels(m)) == 2


@requires_openems
def test_a_foreign_nets_pad_is_not_a_cover(monkeypatch):
    """Only the via's own net's drawn pads count."""
    drawn = export_stages._draw_pads

    def relabelled(b, *a):
        out = drawn(b, *a)
        b.smd_pads[:] = [(ly, -1, c) for ly, _net, c in b.smd_pads]
        return out
    from kicad_mcp.openems import export
    monkeypatch.setattr(export, "_draw_pads", relabelled)
    assert _export().summary["via_pads_covered"] == 1    # the short's square only


# --- the gate still refuses what the engine does drop ------------------------

@pytest.mark.parametrize("dropped", ["metal_GND (Cylinder)", "metal_GND_via (Cylinder)"])
def test_a_dropped_via_still_voids_the_verdict(dropped):
    """The log names only kind and property, so a barrel's drop reads the same
    as a pad's: no name is benign."""
    reasons, notes = _dropped_copper({"dropped_primitives": [dropped]}, BOARD, "AE1",
                                     matched=True)
    assert len(reasons) == 1 and notes == [] and dropped in reasons[0]
    assert any(mark in reasons[0] for mark in _RIG_REASON_MARKS)


@requires_openems
@pytest.mark.openems
@pytest.mark.parametrize("board, port, n", [
    (BOARD, PORT, 1),
    (BOARD.with_name("lora_matched.kicad_pcb"),
     {"at": [10.2949, 47.0], "width_mm": 1.45276, "axis": "y"}, 2)])
def test_the_engine_drops_nothing_on_the_emitted_board(tmp_path, monkeypatch, board, port, n):
    assert _unused(tmp_path, board, port, resolution_mm=0.5, min_gap_mm=0.1) == []
    # control: with the pads drawn, the engine reports them on this same mesh
    monkeypatch.setattr(export_stages, "_via_pad_is_covered", lambda *a: False)
    assert _unused(tmp_path, board, port, resolution_mm=0.5,
                   min_gap_mm=0.1) == [("Cylinder", "metal_GND")] * n


@requires_openems
@pytest.mark.openems
def test_a_mesh_that_loses_a_barrel_is_still_reported_and_refused(tmp_path):
    """At 4 mm the engine loses more cylinders than the board has drawn pads,
    so a barrel is among them, and the gate refuses on it."""
    unused = _unused(tmp_path, BOARD, PORT, resolution_mm=4.0, min_gap_mm=1.33)
    lost = [u for u in unused if u == ("Cylinder", "metal_GND")]
    assert len(lost) > _export().summary["via_pads"]
    reasons, _ = _dropped_copper(
        {"dropped_primitives": sorted({f"{p} ({k})" for k, p in unused})}, BOARD, "AE1",
        matched=True)
    assert len(reasons) == 1 and "metal_GND (Cylinder)" in reasons[0]
