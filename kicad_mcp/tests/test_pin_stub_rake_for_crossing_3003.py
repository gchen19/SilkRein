"""SR-3003 — a run with one rake that only a crossing clears leaves the pin and takes the crossing.

The geometry is round-6 ``daq_node``'s (arm E, a 93-part sheet; the full build is ~40 min)
at the point the wire-hygiene stage reaches its maze step, cut down to the two nets and two
parts involved. The spec pins header J2 under U1; SWCLK (U1.24 -> J2.1) and SWDIO
(U1.25 -> J2.3) leave adjacent pins on U1's left side. The uncross pass had moved SWCLK off
SWDIO and one grid step into U1's pin band, across U1.25's stub, and neither trade rule
after it would pay the crossing back. ``build_project`` refused the sheet
(``strict_wire_on_pin``).
"""
import itertools

import pytest

from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry import wire_cleanup as wc
from kicad_mcp.authoring.sch_gd.layer1_geometry.pin_stub_maze import (
    maze_escape_pin_stub_rakes,
    stage_maze_escape,
)

_SWCLK = [(307.34, 247.65), (309.88, 247.65), (309.88, 274.32), (330.2, 274.32)]
_SWDIO = [(307.34, 250.19), (307.34, 279.4), (330.2, 279.4)]


def _sheet():
    geometry = Geometry(wires=[
        WireSeg(a=run[i], b=run[i + 1], net=net)
        for net, run in (("SWCLK", _SWCLK), ("SWDIO", _SWDIO)) for i in range(len(run) - 1)])
    pin_tips = {("U1", "24"): (307.34, 247.65), ("U1", "25"): (307.34, 250.19),
                ("J2", "1"): (330.2, 274.32), ("J2", "2"): (330.2, 276.86),
                ("J2", "3"): (330.2, 279.4)}
    kw = {
        "ref_bboxes": {"U1": (311.15, 172.72, 354.33, 256.54),
                       "J2": (334.01, 273.05, 336.55, 280.67)},
        "pin_tips": pin_tips,
        "net_pins": {"SWCLK": {("U1", "24"), ("J2", "1")},
                     "SWDIO": {("U1", "25"), ("J2", "3")}},
        "pin_outward": {(round(x, 3), round(y, 3)): (-1.0, 0.0) for x, y in pin_tips.values()},
    }
    return geometry, kw


def _segs(geometry, net):
    return [(w.a, w.b) for w in geometry.wires if w.net == net]


def _rakes(geometry, kw) -> int:
    stubs = [(xy, st) for key, xy in kw["pin_tips"].items() if key not in kw["net_pins"]["SWCLK"]
             for st in [wc._pin_stub_seg(xy, kw["ref_bboxes"][key[0]])] if st is not None]
    return wc._run_stub_crossings(_segs(geometry, "SWCLK"), stubs)


def _crossings(geometry) -> int:
    return wc._crossings_of_segs(_segs(geometry, "SWCLK"), _segs(geometry, "SWDIO"))


def test_neither_fan_pass_pays_one_crossing_for_one_rake():
    """Characterises the defect: both passes leave the run on U1.25 (main's shipped state)."""
    geometry, kw = _sheet()
    assert (_rakes(geometry, kw), _crossings(geometry)) == (1, 0)
    assert wc.resolve_pin_stub_crossings(geometry, **kw) == 0
    assert wc.resolve_pin_stub_crossings(geometry, allow_crossing_trade=True, **kw) == 0
    assert (_rakes(geometry, kw), _crossings(geometry)) == (1, 0)


def test_the_run_leaves_the_pin_and_takes_the_crossing():
    geometry, kw = _sheet()
    diag = Diagnostics()
    assert maze_escape_pin_stub_rakes(geometry, diag=diag, **kw) == 1
    assert _rakes(geometry, kw) == 0
    run = wc._build_runs([w for w in geometry.wires if w.net == "SWCLK"])
    assert len(run) == 1 and {run[0][0], run[0][-1]} == {_SWCLK[0], _SWCLK[-1]}
    assert _segs(geometry, "SWDIO") == list(itertools.pairwise(_SWDIO))
    bodies = list(kw["ref_bboxes"].values())
    foreign = [xy for key, xy in kw["pin_tips"].items() if key not in kw["net_pins"]["SWCLK"]]
    assert wc._polyline_clean(run[0], bodies, foreign, 0.2, [])
    # the maze has no route with fewer rakes + crossings; the fan shape pays one crossing
    assert [r.rule for r in diag.records] == ["pin_stub_rake_for_crossing"]
    assert _crossings(geometry) == 1


def test_the_shape_is_withheld_where_the_derake_lever_will_label_the_net():
    geometry, kw = _sheet()
    before = list(geometry.wires)
    assert maze_escape_pin_stub_rakes(geometry, pay_crossings=False, **kw) == 0
    assert geometry.wires == before


def test_a_refused_shape_is_put_back_exactly():
    geometry, kw = _sheet()
    before = list(geometry.wires)
    assert maze_escape_pin_stub_rakes(geometry, accept=lambda: False, **kw) == 0
    assert geometry.wires == before


@pytest.mark.parametrize("after, kept", [(((0, 0, 6, 0), 0), 1),      # rake gone for a SOFT
                                         (((1, 0, 6, 0), 1), 0),      # scorer still sees it
                                         (((1, 0, 6, 0), 0), 0),      # a LETHAL took its place
                                         (((0, 1, 5, 0), 0), 0)])     # paid a HARD, not a crossing
def test_the_stage_gate_judges_the_fan_shape_too(after, kept):
    geometry, kw = _sheet()
    before = list(geometry.wires)
    scores = iter([((1, 0, 5, 0), 1), after, after])
    n = stage_maze_escape(geometry, lex_rake_of=lambda _t: next(scores),
                          serialize=lambda: "", **kw)
    assert n == kept
    assert (geometry.wires != before) == bool(kept)


def test_every_build_but_the_shipped_one_puts_the_shape_back_and_counts_it():
    """Like the SR-2124 repair: no selector candidate or lever A/B frame is redrawn."""
    geometry, kw = _sheet()
    before = list(geometry.wires)
    report: dict = {}
    scores = iter([((1, 0, 5, 0), 1), ((0, 0, 6, 0), 0)])
    n = stage_maze_escape(geometry, lex_rake_of=lambda _t: next(scores), serialize=lambda: "",
                          defer_paid=True, report=report, **kw)
    assert n == 0 and report == {"paid_pending": 1}
    assert geometry.wires == before


def test_a_refused_shape_is_not_counted_for_the_shipped_build():
    geometry, kw = _sheet()
    report: dict = {}
    refused = ((0, 1, 5, 0), 0)          # the fan shape, then the maze's paid route (#1078)
    scores = iter([((1, 0, 5, 0), 1), refused, refused])
    stage_maze_escape(geometry, lex_rake_of=lambda _t: next(scores), serialize=lambda: "",
                      defer_paid=True, report=report, **kw)
    assert report == {}
