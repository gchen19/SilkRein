"""Issue SR-2206 — the exporter sizes the substrate from the BOARD OUTLINE, not
the copper.

With the mesh axis closed (SR-2189), the SR-767 gate on an emitted IFA board still
read +3.0 % (2.44 GHz) / +5.2 % (5.5 GHz) above the tuner at the same 0.30 mm
cell. The attribution ladder (LIMITATIONS "openEMS antenna tuner vs gate")
found the axis in the exporter: it sized the substrate from the union of pour
outlines, track endpoints and copper graphics, so the 1 mm of laminate the
emitter puts PAST the arm's outer edge (``edge_gap_mm`` — the emitted
Edge.Cuts) vanished from the gate's model while the tuner's rig has it. An
edge-mounted arm is loaded by that dielectric; without it the resonance reads
high, by +8 % on the 5.5 GHz board at the tuner's mesh.

These tests pin: the outline is the substrate (union-ed with the copper), the
source is reported, copper past the outline is modelled AND warned about, and
an emitted IFA board exports to the tuner's ``board_w_mm``.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.openems import export_to_csxcad
from tests.conftest import requires_openems_bindings

requires_openems = requires_openems_bindings

_HEAD = """(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))
\t(paper "A4")
\t(layers (0 "F.Cu" signal) (31 "B.Cu" signal) (44 "Edge.Cuts" user))
\t(net 0 "") (net 1 "SIG") (net 2 "GND")
\t(segment (start 1 1) (end 11 1) (width 0.3) (layer "F.Cu") (net 1)
\t\t(uuid "00000000-0000-0000-0000-000000000001"))
\t(zone (net 2) (net_name "GND") (layer "B.Cu")
\t\t(uuid "00000000-0000-0000-0000-000000000002")
\t\t(polygon (pts (xy 0 0) (xy 40 0) (xy 40 30) (xy 0 30))))
"""


def _edge(x0, y0, x1, y1) -> str:
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    out = []
    for i, (ax, ay) in enumerate(pts):
        bx, by = pts[(i + 1) % 4]
        out.append(f'\t(gr_line (start {ax} {ay}) (end {bx} {by}) '
                   f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") '
                   f'(uuid "00000000-0000-0000-0000-00000000001{i}"))\n')
    return "".join(out)


def _board(tmp_path: Path, name: str, edge: str | None) -> Path:
    pcb = tmp_path / f"{name}.kicad_pcb"
    pcb.write_text(_HEAD + (edge or "") + ")\n")
    return pcb


@requires_openems
def test_substrate_is_the_outline_not_the_copper(tmp_path):
    # Copper spans (0,0)-(40,30); the board is cut 1 mm further on every side.
    m = export_to_csxcad(_board(tmp_path, "outline", _edge(-1, -1, 41, 31)))
    assert m.board_bbox_mm == pytest.approx((-1.0, -1.0, 41.0, 31.0))
    sb = m.summary["substrate_bbox"]
    assert sb["source"] == "edge_cuts"
    assert sb["mm"] == pytest.approx([-1.0, -1.0, 41.0, 31.0])
    assert not [w for w in m.warnings if "Edge.Cuts" in w]
    # The substrate primitive itself follows the bbox.
    sub = [p for p in m.csx.GetAllProperties() if p.GetName().startswith("substrate")]
    assert len(sub) == 1
    bb = sub[0].GetAllPrimitives()[0].GetBoundBox()
    assert (bb[0][0], bb[0][1], bb[1][0], bb[1][1]) == pytest.approx((-1.0, -1.0, 41.0, 31.0))


@requires_openems
def test_no_outline_falls_back_to_the_copper_and_says_so(tmp_path):
    m = export_to_csxcad(_board(tmp_path, "bare", None))
    assert m.board_bbox_mm == pytest.approx((0.0, 0.0, 40.0, 30.0))
    assert m.summary["substrate_bbox"]["source"] == "copper"


@requires_openems
def test_copper_past_the_outline_is_modelled_and_warned(tmp_path):
    # Outline smaller than the pour: a defect, but the copper is real — the
    # substrate is the union and the exporter says so.
    m = export_to_csxcad(_board(tmp_path, "overhang", _edge(0, 0, 40, 20)))
    assert m.board_bbox_mm == pytest.approx((0.0, 0.0, 40.0, 30.0))
    assert m.summary["substrate_bbox"]["source"] == "edge_cuts"
    assert any("reaches past the Edge.Cuts outline" in w for w in m.warnings)


@requires_openems
def test_emitted_ifa_board_exports_to_the_tuners_substrate(tmp_path):
    """The gate's model of an emitted board must carry the emitter's
    ``edge_gap_mm`` of laminate past the arm — the SR-2206 axis."""
    from kicad_mcp.openems.ifa_geometry import (
        _feed_width_mm,
        _ifa_layout,
        emit_ifa_board,
        ifa_dimensions_mm,
    )

    dims = ifa_dimensions_mm(f0_hz=5.5e9, eps_r=4.4, h_mm=1.0, height_mm=2.5,
                             trace_width_mm=0.5, feed_frac=0.35)
    lay = _ifa_layout(dims, gnd_len_mm=30.0, gnd_width_mm=50.0,
                      feed_width_mm=_feed_width_mm(50.0, 1.0, 4.4),
                      edge_gap_mm=1.0, meander=None)
    fake = {"ok": True, "dims": dims, "layout": lay,
            "setup": {"f0_hz": 5.5e9, "eps_r": 4.4, "h_mm": 1.0}}
    out = emit_ifa_board(fake, tmp_path / "ifa.kicad_pcb")
    m = export_to_csxcad(out["path"], honor_copper_keepouts=True)
    # The arm's outer edge is 1 mm inside the outline; the copper bbox stops at
    # the arm, the outline (and now the substrate) at board_w.
    arm_top = max(q[3] for q in lay["arm_rects"])
    assert lay["board_w_mm"] == pytest.approx(arm_top + 1.0)
    assert m.board_bbox_mm == pytest.approx((0.0, 0.0, lay["board_l_mm"], lay["board_w_mm"]))
    assert m.summary["substrate_bbox"]["source"] == "edge_cuts"
