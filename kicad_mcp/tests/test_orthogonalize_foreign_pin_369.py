"""#369 — ``orthogonalize_wires`` must not rebuild a diagonal through a foreign pin.

KiCad bonds a wire to every pin tip it touches. On tps546c25 under the
``label_eclipse_slides`` lever, a nudged C9 left a VOUT diagonal whose first L
candidate turned its corner on R8 pin 1 (PMB_ADDR), and the whole VOUT net
shipped as PMB_ADDR. The unit rows replay that exact diagonal; the slow row
re-builds the sheet.
"""
from __future__ import annotations

import json

import pytest
from silkroute.schematic.authoring.sch_gd.layer1_geometry.foreign_pin_touch import (
    foreign_pin_count,
)

from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_cleanup import orthogonalize_wires

#: The tps546c25 diagonal: C9 pin 1 (VOUT) to the VOUT label anchor.
C9_PIN, LABEL = (106.68, 124.46), (114.3, 119.38)
#: R8 pin 1 (PMB_ADDR): the corner of the first L candidate.
R8_PIN = (114.3, 124.46)


def _ortho(pin_net_at):
    g = Geometry()
    g.wires.append(WireSeg(a=C9_PIN, b=LABEL, net="VOUT"))
    assert orthogonalize_wires(g, pin_net_at=pin_net_at) == 1
    return [(w.a, w.b) for w in g.wires]


def _corners(segs):
    return {tuple(round(c, 3) for c in p) for s in segs for p in s} - {C9_PIN, LABEL}


def test_without_the_pin_map_the_corner_lands_on_the_foreign_pin():
    """The control: the old key picks the L through R8 pin 1."""
    assert R8_PIN in _corners(_ortho(None))


def test_a_foreign_pin_on_the_corner_moves_the_dogleg():
    segs = _ortho({R8_PIN: "PMB_ADDR"})
    assert R8_PIN not in _corners(segs)
    pts = [segs[0][0]] + [s[1] for s in segs]
    assert foreign_pin_count(pts, "VOUT", {R8_PIN: "PMB_ADDR"}) == 0


def test_a_same_net_pin_on_the_corner_is_not_a_short():
    """A pin of the wire's own net may carry the corner: no move, byte-identical."""
    assert _ortho({R8_PIN: "VOUT"}) == _ortho(None)


def test_the_count_sees_legs_and_corners_but_not_the_own_ends():
    pts = [(0.0, 0.0), (5.08, 0.0), (5.08, 5.08)]
    assert foreign_pin_count(pts, "A", {(2.54, 0.0): "B"}) == 1     # on a leg
    assert foreign_pin_count(pts, "A", {(5.08, 0.0): "B"}) == 1     # the corner
    assert foreign_pin_count(pts, "A", {(0.0, 0.0): "B"}) == 0      # own end
    assert foreign_pin_count(pts, "A", {(2.54, 1.27): "B"}) == 0    # off the path
    assert foreign_pin_count(pts, "A", None) == 0


@pytest.mark.slow
def test_tps546c25_under_the_eclipse_lever_keeps_its_netlist():
    """The sheet the defect was measured on: no net_merge, netlist as the spec."""
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.verification import netlist as NL
    from kicad_mcp.authoring.sch_gd.verification.golden import _combo_path
    from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec

    spec = load_spec("tps546c25")
    combo = json.loads(_combo_path("tps546c25").read_text()).get("combo") or {}
    combo = {k: v for k, v in combo.items() if k != "label_eclipse_slides"}
    res = _run_once(spec, **combo, label_eclipse_slides=True)
    unrepaired = [r for r in res.diag.records
                  if r.component == "terminal_gate" and r.decision == "unrepaired"]
    assert not unrepaired, [r.rationale for r in unrepaired]
    ok, detail = NL.compare(NL.emitted_netlist_inprocess(res, spec), NL.spec_netlist(spec))[:2]
    assert ok, detail
