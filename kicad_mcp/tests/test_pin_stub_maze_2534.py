"""SR-2534 — a run the pin-stub fan cannot get off a foreign pin stub is routed round it.

The fixture is the wire-hygiene stage's own input on solar_charger_full's ``sheet_p1``
(96 parts; the full build is ~2 h), trimmed to the window round U8: ``Net-(L2-Pad2)``
runs L2.2 -> U2.2 straight through U2's body. On main the stage's passes left it across
the U8.3 and U8.4 stubs and ``build_project`` refused the sheet (``strict_wire_on_pin``).
"""
import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.ir import Geometry, PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry import wire_cleanup as wc
from kicad_mcp.authoring.sch_gd.layer1_geometry.pin_stub_maze import (
    maze_escape_pin_stub_rakes,
    stage_maze_escape,
)

_FIXTURE = Path(__file__).parent / "datasets" / "pin_stub_maze_2534" / "sheet_p1_u8_window.json"
_NET = "Net-(L2-Pad2)"


def _load():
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
    return d, geometry, kw


def _rakes(geometry, kw) -> int:
    own = kw["net_pins"][_NET]
    stubs = [(xy, st) for key, xy in kw["pin_tips"].items() if key not in own
             for st in [wc._pin_stub_seg(xy, kw["ref_bboxes"][key[0]])] if st is not None]
    segs = [(w.a, w.b) for w in geometry.wires if w.net == _NET]
    return wc._run_stub_crossings(segs, stubs)


def _after_fan_passes():
    """The stage's passes as main ran them: dirty-hop reroute, then both pin-stub passes."""
    d, geometry, kw = _load()
    wc.reroute_dirty_hops(
        geometry, net_members={n: set(m) for n, m in d["net_members"].items()},
        escape_lengths=tuple(d["escape_lengths"]), **kw)
    wc.resolve_pin_stub_crossings(geometry, **kw)
    wc.resolve_pin_stub_crossings(geometry, allow_crossing_trade=True, **kw)
    return geometry, kw


def _ends(geometry):
    pts = [p for w in geometry.wires if w.net == _NET for p in (w.a, w.b)]
    return sorted(p for p in pts if pts.count(p) == 1)


def test_the_fan_passes_leave_the_run_on_two_stubs():
    """Characterises the defect: nothing in the fan clears it (this is main's shipped state)."""
    geometry, kw = _after_fan_passes()
    assert _rakes(geometry, kw) == 2


def test_maze_escape_clears_the_rake_and_keeps_the_ends():
    geometry, kw = _after_fan_passes()
    ends = _ends(geometry)
    assert maze_escape_pin_stub_rakes(geometry, **kw) == 1
    assert _rakes(geometry, kw) == 0
    assert _ends(geometry) == ends == sorted([(267.97, 142.24), (283.21, 85.09)])
    run = wc._build_runs([w for w in geometry.wires if w.net == _NET])
    assert len(run) == 1
    foreign_tips = [xy for key, xy in kw["pin_tips"].items() if key not in kw["net_pins"][_NET]]
    assert wc._polyline_clean(run[0], list(kw["ref_bboxes"].values()), foreign_tips, 0.2, [])
    # every free corner on the 1.27 mm grid: serialize writes the run where it was vetted
    for x, y in run[0][1:-1]:
        assert abs(x / 1.27 - round(x / 1.27)) < 1e-6 and abs(y / 1.27 - round(y / 1.27)) < 1e-6


def test_a_refused_reroute_is_put_back_exactly():
    geometry, kw = _after_fan_passes()
    before = list(geometry.wires)
    assert maze_escape_pin_stub_rakes(geometry, accept=lambda: False, **kw) == 0
    assert geometry.wires == before


def test_a_sheet_with_no_rake_is_not_scored_or_changed():
    geometry, kw = _after_fan_passes()
    maze_escape_pin_stub_rakes(geometry, **kw)
    before = list(geometry.wires)

    def _never(*_a, **_k):
        pytest.fail("a rake-free sheet must not be serialized or scored")

    assert stage_maze_escape(geometry, lex_rake_of=_never, serialize=_never, **kw) == 0
    assert geometry.wires == before


@pytest.mark.parametrize("after, kept", [(((0, 0, 0, 0), 0), 1),      # rake gone, tiers held
                                         (((0, 1, 0, 0), 0), 0),      # rake gone, a HARD added
                                         (((0, 0, 0, 0), 2), 0)])     # scorer still sees the rake
def test_stage_gate_is_the_rake_trade_contract(after, kept):
    geometry, kw = _after_fan_passes()
    before = list(geometry.wires)
    scores = iter([((0, 0, 0, 0), 2), after])
    n = stage_maze_escape(geometry, lex_rake_of=lambda _t: next(scores),
                          serialize=lambda: "", **kw)
    assert n == kept
    assert (geometry.wires != before) == bool(kept)


def test_a_refusal_also_puts_back_what_the_scoring_serialize_moved():
    """Serializing a candidate may turn a glyph for it (bq25622's GND); a refusal undoes that."""
    geometry, kw = _after_fan_passes()
    glyph = geometry.power_symbols[0]
    was = (glyph.rotation, glyph.sym_at, list(glyph.stub))
    calls = []

    def serialize():
        calls.append(1)
        if len(calls) > 1:                      # the candidate's serialize, not the baseline's
            glyph.rotation, glyph.sym_at = 270.0, (0.0, 0.0)
            glyph.stub.append((0.0, 0.0))
        return ""

    scores = iter([((0, 0, 0, 0), 2), ((0, 0, 0, 0), 2)])
    assert stage_maze_escape(geometry, lex_rake_of=lambda _t: next(scores),
                             serialize=serialize, **kw) == 0
    assert (glyph.rotation, glyph.sym_at, list(glyph.stub)) == was
