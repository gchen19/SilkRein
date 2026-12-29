"""#1078 — the maze's route is offered to the step that may pay crossings to leave a pin.

The fixture is the maze step's own input on solar_charger_full's ``sheet_p1`` (the full
build takes over an hour), trimmed to the window round J4. ``Net-(J4-Pad2)`` ran from R20.1
to J4.2 beside J4, across J4.6 and J4.8. The maze had a route on no pin for two wire
crossings; the total rule turned it down (2 against 2), the paid step looked at the fan
shapes alone, and ``build_project`` refused the sheet (``strict_wire_on_pin``).
"""
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.ir import Geometry, PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry import pin_stub_maze as psm
from kicad_mcp.authoring.sch_gd.layer1_geometry import wire_cleanup as wc

_FIXTURE = Path(__file__).parent / "datasets" / "pin_stub_maze_1078" / "sheet_p1_j4_window.json"
_NET = "Net-(J4-Pad2)"
_ENDS = [(204.47, 154.94), (220.98, 120.65)]


def _sheet():
    d = json.loads(_FIXTURE.read_text())
    geometry = Geometry(
        wires=[WireSeg(a=(ax, ay), b=(bx, by), net=net) for net, ax, ay, bx, by in d["wires"]],
        power_symbols=[PowerSym(at=tuple(p["at"]), net=p["net"],
                                sym_at=tuple(p["sym_at"]) if p["sym_at"] else None,
                                stub=[tuple(q) for q in p["stub"]])
                       for p in d["power_symbols"]])
    kw = {
        "ref_bboxes": {r: tuple(bb) for r, bb in d["ref_bboxes"].items()},
        "pin_tips": {(r, pad): (x, y) for r, pad, x, y in d["pin_tips"]},
        "net_pins": {n: {tuple(p) for p in pins} for n, pins in d["net_pins"].items()},
        "pin_outward": {(round(x, 3), round(y, 3)): (ox, oy)
                        for x, y, ox, oy in d["pin_outward"]},
        "power_nets": frozenset(d["power_nets"]),
    }
    return geometry, kw


def _on_pins(geometry, kw) -> int:
    stubs = [(xy, st) for key, xy in kw["pin_tips"].items() if key not in kw["net_pins"][_NET]
             for st in [wc._pin_stub_seg(xy, kw["ref_bboxes"][key[0]])] if st is not None]
    return wc._run_stub_crossings([(w.a, w.b) for w in geometry.wires if w.net == _NET], stubs)


def _crossings(geometry) -> int:
    return wc._crossings_of_segs([(w.a, w.b) for w in geometry.wires if w.net == _NET],
                                 [(w.a, w.b) for w in geometry.wires if w.net != _NET])


def _drawn(wires):
    return sorted((w.net, *sorted((w.a, w.b))) for w in wires)


def _stage(geometry, kw, *scores, **more):
    it = iter(scores)
    return psm.stage_maze_escape(geometry, lex_rake_of=lambda _t: next(it),
                                 serialize=lambda: "", **kw, **more)


def test_no_fan_shape_gets_the_run_off_the_pins(monkeypatch):
    """Characterises the defect: two pins, no crossing, and the fan alone cannot clear it."""
    geometry, kw = _sheet()
    assert (_on_pins(geometry, kw), _crossings(geometry)) == (2, 0)
    offered = []
    fan = psm._fan_candidate
    monkeypatch.setattr(psm, "_fan_candidate", lambda *a: offered.append(fan(*a)))
    psm.maze_escape_pin_stub_rakes(geometry, accept=lambda: False, **kw)
    assert offered == [None]


def test_the_run_takes_the_maze_route_and_pays_two_crossings():
    geometry, kw = _sheet()
    others = [w for w in geometry.wires if w.net != _NET]
    diag = Diagnostics()
    assert psm.maze_escape_pin_stub_rakes(geometry, diag=diag, **kw) == 1
    assert (_on_pins(geometry, kw), _crossings(geometry)) == (0, 2)
    runs = wc._build_runs([w for w in geometry.wires if w.net == _NET])
    assert len(runs) == 1 and sorted((runs[0][0], runs[0][-1])) == _ENDS
    foreign = [xy for key, xy in kw["pin_tips"].items() if key not in kw["net_pins"][_NET]]
    assert wc._polyline_clean(runs[0], list(kw["ref_bboxes"].values()), foreign, 0.2,
                              [(w.a, w.b) for w in others])
    assert _drawn(w for w in geometry.wires if w.net != _NET) == _drawn(others)
    (record,) = diag.records
    assert record.rule == "pin_stub_rake_for_crossing"
    assert "maze route 0 stub(s), 2 crossing(s) vs 0" in record.rationale


def test_the_route_is_withheld_where_the_derake_lever_will_label_the_net():
    geometry, kw = _sheet()
    before = list(geometry.wires)
    assert psm.maze_escape_pin_stub_rakes(geometry, pay_crossings=False, **kw) == 0
    assert geometry.wires == before


@pytest.mark.parametrize("after, kept", [(((0, 0, 7, 0), 0), 1),      # both pins for two SOFT
                                         (((2, 0, 7, 0), 2), 0),      # the scorer still sees them
                                         (((0, 1, 5, 0), 0), 0)])     # paid a HARD, not crossings
def test_the_score_gate_judges_the_route(after, kept):
    geometry, kw = _sheet()
    before = list(geometry.wires)
    assert _stage(geometry, kw, ((2, 0, 5, 0), 2), after) == kept
    assert (geometry.wires != before) == bool(kept)


def test_only_the_shipped_build_draws_it():
    geometry, kw = _sheet()
    before = list(geometry.wires)
    report: dict = {}
    assert _stage(geometry, kw, ((2, 0, 5, 0), 2), ((0, 0, 7, 0), 0),
                  defer_paid=True, report=report) == 0
    assert report == {"paid_pending": 1}
    assert geometry.wires == before


_A, _B, _C = [(0.0, 0.0), (1.0, 0.0)], [(0.0, 0.0), (0.0, 1.0)], [(0.0, 0.0), (2.0, 0.0)]


@pytest.mark.parametrize("maze_paid, fan, order", [
    ((_A, 0, 2), (_B, 1, 0), ["maze route", "fan shape"]),   # fewer pins first
    ((_A, 0, 2), (_B, 0, 1), ["fan shape", "maze route"]),   # then fewer crossings
    ((_A, 0, 1), (_B, 0, 1), ["fan shape", "maze route"]),   # a tie stays as it was drawn before
    ((_A, 0, 2), None, ["maze route"]),
    (None, (_B, 1, 0), ["fan shape"]),
    (None, None, []),
])
def test_the_paid_shapes_are_tried_fewest_pins_first(maze_paid, fan, order):
    assert [what for _r, what, _s in psm._shapes(None, maze_paid, lambda: fan)] == order


def test_a_free_maze_route_comes_before_any_paid_shape():
    asked = []
    shapes = psm._shapes((_C, 0, 0), (_A, 0, 2), lambda: asked.append(1))
    assert next(shapes) == ("pin_stub_maze_escape", "maze route", (_C, 0, 0))
    assert not asked            # a kept free route never costs a look at the fan


def test_a_shape_left_for_the_shipped_build_is_counted_once(monkeypatch):
    """With two paid shapes on offer, the one that passes ends the search for this run."""
    geometry, kw = _sheet()
    fan = [_ENDS[0], (204.47, 139.7), (250.19, 139.7), (250.19, 120.65), _ENDS[1]]
    monkeypatch.setattr(psm, "_fan_candidate", lambda *a: (fan, 1, 3))
    report: dict = {}
    good = ((0, 0, 7, 0), 0)
    assert _stage(geometry, kw, ((2, 0, 5, 0), 2), good, good, defer_paid=True, report=report) == 0
    assert report == {"paid_pending": 1}
