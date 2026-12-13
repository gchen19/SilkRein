"""SR-1855 — the wires a ``draw`` pose drew are the author's.

Layer 1's wire passes ran over the whole sheet without knowing which wires a
pose had drawn, and rerouted them silently. On the SR-1852 bench's afe4ch
layouts 22 of 127 posed segments did not ship as drawn: 12 were legibility
reroutes (crossings and pin-text grazes — this file), 10 were Layer-2
retractions (SR-1856).

Two contracts:

* **frozen for legibility** — ``resolve_wire_crossings`` and
  ``resolve_pin_text_grazes`` never reroute a posed net;
* **never silent** — a posed run a REPAIR pass still redraws (it ran through a
  body, along a body edge, across a foreign pin or over another wire) leaves a
  ``posed_wires`` record naming the entry, the segments and the reason.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd import posed_wire_report as PWR
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.ir import Geometry, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_cleanup import (
    resolve_pin_text_grazes,
    resolve_wire_crossings,
)

_CORPUS = Path(__file__).parent / "datasets" / "draw_corpus"
_NAMES = sorted(p.name for p in _CORPUS.iterdir() if (p / "spec.json").is_file())

# The corpus fixtures whose posed run genuinely collides, and what with.
# SR-1855 knee search: to_pin_end (SIG through U1), to_jog_three_legs (SIG along U1's
# edge) and to_gate_unit_pin_1861 (INNB through U1#u2) now pose a clean knee at
# Layer 2 and ship as drawn — tests/test_knee_search_1855.py holds them, and their
# old reports with the search switched off.
_REDRAWN = {
    "leg_collision_1191": {"VDD": "rakes a foreign pin's stub"},
}


def _run(name):
    spec = json.loads((_CORPUS / name / "spec.json").read_text())
    diag = Diagnostics()
    res = _run_once(spec, diag=diag)
    return res, [r for r in diag.records if r.component == "posed_wires"], diag


@pytest.mark.parametrize("name", _NAMES)
def test_every_rewritten_posed_wire_is_reported_with_its_reason(name):
    res, recs, diag = _run(name)
    lost = PWR.rewritten(res.geometry)
    # the report is exactly the comparison — nothing lost goes unsaid
    assert {r.subject for r in recs} == set(lost)
    want = _REDRAWN.get(name, {})
    assert {r.subject: r.features["why"] for r in recs}.keys() == want.keys(), \
        [(r.subject, r.rationale) for r in recs]
    for r in recs:
        assert want[r.subject] in r.features["why"], r.rationale
        assert r.features["draw"] and r.features["draw"].startswith("draw[")
        assert r.features["segments"]
    # ...and it never displaces the entry's own decision record
    last = {r.subject: r for r in diag.records if r.component == "user_pose"}
    assert all(r.decision in ("posed", "declined", "stretched") for r in last.values())


def test_no_draw_no_snapshot():
    spec = json.loads((_CORPUS / "series_only" / "spec.json").read_text())
    spec.pop("draw")
    diag = Diagnostics()
    res = _run_once(spec, diag=diag)
    assert res.geometry.posed_nets == frozenset() and res.geometry.posed_wires == ()
    assert not [r for r in diag.records if r.component == "posed_wires"]


# --- the legibility passes, on a drawn cross -----------------------------------

def _cross(posed=frozenset()):
    """Net A runs left-right, net B top-bottom, crossing at (10, 0)."""
    g = Geometry(part_poses={})
    g.wires.extend([WireSeg(a=(0.0, 0.0), b=(20.32, 0.0), net="A"),
                    WireSeg(a=(10.16, -10.16), b=(10.16, 10.16), net="B")])
    g.posed_nets = frozenset(posed)
    pins = {("P1", "1"): (0.0, 0.0), ("P2", "1"): (20.32, 0.0),
            ("P3", "1"): (10.16, -10.16), ("P4", "1"): (10.16, 10.16)}
    nets = {"A": {("P1", "1"), ("P2", "1")}, "B": {("P3", "1"), ("P4", "1")}}
    return g, pins, nets


def _wires(g, net):
    return sorted((w.a, w.b) for w in g.wires if w.net == net)


def test_crossing_pass_reroutes_the_other_net_not_the_posed_one():
    free, pins, nets = _cross()
    assert resolve_wire_crossings(free, ref_bboxes={}, net_pins=nets, pin_tips=pins) == 1
    assert _wires(free, "A") != [((0.0, 0.0), (20.32, 0.0))]     # A is first, so A moves

    held, pins, nets = _cross(posed={"A"})
    assert resolve_wire_crossings(held, ref_bboxes={}, net_pins=nets, pin_tips=pins) == 1
    assert _wires(held, "A") == [((0.0, 0.0), (20.32, 0.0))]     # A drawn as posed
    assert _wires(held, "B") != [((10.16, -10.16), (10.16, 10.16))]

    both, pins, nets = _cross(posed={"A", "B"})
    assert resolve_wire_crossings(both, ref_bboxes={}, net_pins=nets, pin_tips=pins) == 0


def test_pin_text_pass_leaves_a_posed_net_on_the_text_it_was_drawn_over():
    text = [(8.0, -1.0, 12.0, 1.0)]                # a pin-name box on A's run
    kw = {"ref_bboxes": {}, "pin_text_bboxes": text}
    free, pins, nets = _cross()
    free.wires[:] = [w for w in free.wires if w.net == "A"]
    assert resolve_pin_text_grazes(free, net_pins=nets, pin_tips=pins, **kw) == 1
    held, pins, nets = _cross(posed={"A"})
    held.wires[:] = [w for w in held.wires if w.net == "A"]
    assert resolve_pin_text_grazes(held, net_pins=nets, pin_tips=pins, **kw) == 0
    assert _wires(held, "A") == [((0.0, 0.0), (20.32, 0.0))]
