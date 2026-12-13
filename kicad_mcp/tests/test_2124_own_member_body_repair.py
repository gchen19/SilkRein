"""SR-2124: a wire run still cut through its OWN net's member body after wire
hygiene is redrawn round it, else labelled — per run, never per net.

The main hop router leaves a net's own multi-pin members out of the net's
obstacle set, so on an ATmega328P with a pull-up on a right-side pin (PD0, pin
30) and the resistor on the left, it draws the 2-pin net straight across the
MCU. Wire hygiene's ``reroute_dirty_hops`` normally redraws such a run, but its
±15 mm candidate fan cannot get round a 71 mm body, so on main the cut ships
(``wire_through_body`` LETHAL; 27 of 41 pull-up combos). The fix is a last
wire-hygiene pass, ``member_body_repair.repair_own_member_body_runs``, that
touches only runs still carrying the defect.

It runs on the SHIPPED build only (``_ship_member_body_repair``, set by
``selection.ship_build`` after lever selection and the rescue, by
``run_on_spec``'s single pass and by ``golden.emit_fixed``). Every other build —
the selector's candidates, the rescue's, the scoring frames — only counts the
runs (``RunResult.member_body_repair_pending``), so the repair can never change
which combo is selected (it did on tps25810 / tps56a37 when it ran everywhere).
"""
from __future__ import annotations

import warnings

import pytest

from kicad_mcp.authoring.sch.cross_cluster import segment_enters_bbox_interior
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.member_body_repair import (
    own_body_cuts,
    repair_own_member_body_runs,
)

_C = {"symbol": "Device:C", "value": "100nF",
      "footprint": "Capacitor_SMD:C_0603_1608Metric"}
_R = {"symbol": "Device:R", "value": "10k",
      "footprint": "Resistor_SMD:R_0603_1608Metric"}
_MCU = {"symbol": "MCU_Microchip_ATmega:ATmega328P-A", "value": "ATmega328P-A",
        "footprint": "Package_QFP:TQFP-32_7x7mm_P0.8mm"}


def _pullup_scene(pins) -> dict:
    """An ATmega328P (VCC pin 4, GND pin 3) with two +5V decoupling caps and one
    10k pull-up from +5V to each MCU pin in ``pins``. Each pull-up's signal net
    is a 2-pin net: the resistor and the MCU pin."""
    parts = [{"ref": "U1", **_MCU}, {"ref": "C3", **_C}, {"ref": "C4", **_C}]
    vcc = [["C3", "1"], ["C4", "1"], ["U1", "4"]]
    nets = []
    for i, p in enumerate(pins):
        r = f"R{14 + i}"
        parts.append({"ref": r, **_R})
        vcc.append([r, "1"])
        nets.append({"name": f"S{p}", "nodes": [[r, "2"], ["U1", p]]})
    nets += [{"name": "+5V", "nodes": vcc},
             {"name": "GND", "nodes": [["C3", "2"], ["C4", "2"], ["U1", "3"]]}]
    return {"parts": parts, "nets": nets}


def _run(spec: dict, **kw):
    """The SHIPPED build of the default combo: what ``_auto_select_levers`` /
    ``golden.emit_fixed`` ship once a combo is chosen."""
    from kicad_mcp.authoring.sch_gd.selection import ship_build
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ship_build(spec, _run_once(spec, **kw), **kw)


def _wires_through(res, ref: str) -> list:
    bb = res.ref_bboxes[ref]
    return [(w.net, w.a, w.b) for w in res.geometry.wires
            if segment_enters_bbox_interior(w.a, w.b, bb)]


# --------------------------------------------------------------------------
# through the real pipeline (the ATmega repro: red on main)
# --------------------------------------------------------------------------

@pytest.mark.parametrize("pins", [
    ("29", "30"),        # main: S30 straight across U1 (1 LETHAL)
    ("29", "23"),        # main: S23 three segments through U1 (2 LETHAL)
    ("29", "30", "31"),  # main: S30 + S31 through U1 (2 LETHAL, 1 HARD)
])
def test_pullup_net_is_not_routed_through_the_mcu(pins):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.glue import _serialized_lex
    spec = _pullup_scene(pins)
    res = _run(spec)
    assert _wires_through(res, "U1") == []
    lex = _serialized_lex(res, parse_spec(spec, strict=False))
    assert lex[:2] == (0, 0), lex


def test_pullup_scene_keeps_the_netlist_exact(tmp_path):
    """The detour must not cost connectivity: kicad-cli's netlist of the emitted
    sheet is the spec's partition."""
    from kicad_mcp.authoring.sch_gd.verification import netlist as N
    spec = _pullup_scene(("29", "30", "31"))
    run = _run(spec)
    nl, _meta = N.emitted_netlist_kicadcli(run, tmp_path, "atm", with_pro=True)
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, diff


# --------------------------------------------------------------------------
# ship frame only: selection never sees the repair
# --------------------------------------------------------------------------

def test_a_candidate_build_only_counts_the_cut():
    """Without the ship flag the build is the pre-SR-2124 build: the cut is still
    there, nothing was repaired or recorded, and the count says one run waits."""
    from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
    diag = Diagnostics()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = _run_once(_pullup_scene(("29", "30")), diag=diag)
    assert _wires_through(res, "U1")
    assert res.member_body_repair_pending == 1
    assert not [r for r in diag.records if r.rule == "own_member_body_cut"]


def test_a_clean_build_is_shipped_as_is():
    """No pending run ⇒ ``ship_build`` returns the very build (no rebuild)."""
    from kicad_mcp.authoring.sch_gd.selection import ship_build
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = _run_once(_pullup_scene(("29",)))
    assert res.member_body_repair_pending == 0
    assert ship_build({}, res, build=lambda *a, **k: pytest.fail("rebuilt")) is res


def test_auto_select_ships_the_repaired_build_of_the_pick(monkeypatch):
    """``_auto_select_levers`` picks with the repair OFF, then ships the pick
    repaired. The selector and the rescue are stubbed so this is one combo."""
    from kicad_mcp.authoring.sch_gd import registry, selection
    seen = []

    def _rescue(spec, combo, res, **kw):
        seen.append(res.member_body_repair_pending)   # the rescue sees the unrepaired build
        return combo, res
    monkeypatch.setattr(registry, "select_lever_combo_registry", lambda spec, **kw: {})
    monkeypatch.setattr(registry, "rescue_levers", _rescue)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = selection._auto_select_levers(_pullup_scene(("29", "30")))
    assert seen == [1]
    assert _wires_through(res, "U1") == []
    assert res.lever_selection["combo"] == {}


def test_run_on_spec_single_pass_ships_repaired():
    """Explicit levers (or the size gate) skip selection: that one pass ships, so
    it carries the repair itself."""
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = run_on_spec(_pullup_scene(("29", "30")), port_labels=False)
    assert res.lever_selection["ran"] is False
    assert _wires_through(res, "U1") == []


def test_golden_emit_is_the_shipped_build(monkeypatch):
    """``golden.emit_fixed`` (what the goldens record) is the ship build."""
    from kicad_mcp.authoring.sch_gd.verification import golden
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import clear
    clear()
    monkeypatch.setattr(golden, "load_spec", lambda fx: _pullup_scene(("29", "30")))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        text = golden.emit_fixed("atm", {})
        shipped = golden._serialize(_run(_pullup_scene(("29", "30"))))
    clear()
    assert text == shipped


# --------------------------------------------------------------------------
# the pass in isolation
# --------------------------------------------------------------------------
#
# U is a multi-pin member of net A (body x 5.08..25.4); R.2's tip sits to its
# left at (0, 0), U.30's tip on its right edge at (27.94, 0) facing +x. The run
# A is the straight line between them — through U.

_U = (5.08, -7.62, 25.4, 7.62)
_A, _B = (0.0, 0.0), (27.94, 0.0)
_TIPS = {("R", "2"): _A, ("U", "30"): _B}
_OUT = {_A: (-1.0, 0.0), _B: (1.0, 0.0)}


def _geom(*runs, net="A"):
    g = Geometry()
    for run in runs:
        g.wires += [WireSeg(a=run[i], b=run[i + 1], net=net) for i in range(len(run) - 1)]
    return g


def _repair(g, ref_bboxes, *, score=None, tips=_TIPS, members=None):
    return repair_own_member_body_runs(
        g, ref_bboxes=ref_bboxes, net_members={"A": members or {"R", "U"}},
        pin_tips=tips, net_pins={"A": set(tips)}, pin_outward=_OUT, score=score)


def _enters(g, bb):
    return [w for w in g.wires if segment_enters_bbox_interior(w.a, w.b, bb)]


def test_cut_run_is_redrawn_round_the_body():
    g = _geom([_A, _B])
    counts = _repair(g, {"U": _U})
    assert counts == {"detour": 1, "label": 0, "kept": 0, "pending": 0}
    assert _enters(g, _U) == []
    ends = {w.a for w in g.wires} | {w.b for w in g.wires}
    assert _A in ends and _B in ends            # pin tips stay connected
    assert g.labels == []


def test_tall_body_detours_beyond_the_fan_reach():
    """A 71 mm body (the ATmega): the hygiene fan's ±15 mm channels cannot get
    round it; this pass's window covers the body, so it can."""
    tall = (5.08, -36.0, 25.4, 36.0)
    g = _geom([_A, _B])
    assert _repair(g, {"U": tall})["detour"] == 1
    assert _enters(g, tall) == []


def test_walled_in_run_becomes_labels_at_its_two_ends_only():
    """No detour (a wall of foreign bodies closes every way round): the RUN is
    replaced by one label at each end. Other runs of the same net stay wires."""
    walls = {"W1": (-50.0, -60.0, 60.0, -9.0), "W2": (-50.0, 9.0, 60.0, 60.0),
             "W3": (-50.0, -60.0, -3.0, 60.0), "W4": (31.0, -60.0, 60.0, 60.0)}
    keep = [(0.0, 0.0), (0.0, 5.08)]                 # another run of A, off U
    g = _geom([_A, _B], keep)
    counts = _repair(g, {"U": _U, **walls})
    assert counts == {"detour": 0, "label": 1, "kept": 0, "pending": 0}
    assert [(w.a, w.b) for w in g.wires] == [tuple(keep)]
    assert sorted(lb.at for lb in g.labels) == sorted([_A, _B])
    assert all(lb.net == "A" for lb in g.labels)
    assert {lb.owner for lb in g.labels} == {("R", "2"), ("U", "30")}


def test_gate_that_sees_a_rise_keeps_the_original():
    g = _geom([_A, _B])
    before = [(w.a, w.b) for w in g.wires]
    scores = iter([(0, 0, 0, 0), (0, 1, 0, 0), (1, 0, 0, 0)])  # base, detour, label
    counts = _repair(g, {"U": _U}, score=lambda: next(scores))
    assert counts == {"detour": 0, "label": 0, "kept": 1, "pending": 0}
    assert [(w.a, w.b) for w in g.wires] == before and g.labels == []


def test_clean_sheet_is_untouched_and_never_scored():
    """No defective run ⇒ the score is never called and the wire list is the
    same objects in the same order (a golden without the defect is byte-stable)."""
    g = _geom([_A, (0.0, -10.0), (27.94, -10.0), _B])
    wires = list(g.wires)

    calls = []
    counts = _repair(g, {"U": _U}, score=lambda: calls.append(1) or (0, 0, 0, 0))
    assert counts == {"detour": 0, "label": 0, "kept": 0, "pending": 0} and calls == []
    assert len(g.wires) == len(wires)
    assert all(a is b for a, b in zip(g.wires, wires, strict=True))


def test_pin_stub_span_and_interior_leaders_are_not_cuts():
    """Within the scorer's own-wiring allowance (a pin stub, <= 5.08 mm inside)
    and a run ending on a pin strictly inside the bbox are not traversals."""
    assert own_body_cuts([(3.0, 0.0), (7.62, 0.0)], {"U": _U}) == []        # 2.54 in
    assert own_body_cuts([(15.0, 0.0), (40.0, 0.0)], {"U": _U}) == []       # leader
    assert own_body_cuts([_A, _B], {"U": _U}) == ["U"]
    assert own_body_cuts([_A, (0.0, -7.62), _B], {"U": _U}) == []           # on outline


def test_run_is_split_at_a_member_pin_it_passes_through():
    """A chain that runs THROUGH a member pin (degree 2 there) is two runs: the
    repair may only replace the part that cuts the body, never orphan the pin."""
    mid = (-2.54, 0.0)
    tips = {**_TIPS, ("Q", "1"): mid}
    g = _geom([(-10.16, 0.0), mid, _A, _B])
    _repair(g, {"U": _U}, tips=tips, members={"R", "U", "Q"})
    segs = {(w.a, w.b) for w in g.wires}
    assert ((-10.16, 0.0), mid) in segs and (mid, _A) in segs
    assert _enters(g, _U) == []


def test_existing_same_net_label_at_an_end_is_not_doubled():
    walls = {"W1": (-50.0, -60.0, 60.0, -9.0), "W2": (-50.0, 9.0, 60.0, 60.0),
             "W3": (-50.0, -60.0, -3.0, 60.0), "W4": (31.0, -60.0, 60.0, 60.0)}
    g = _geom([_A, _B])
    g.labels.append(LabelGlyph(at=_A, net="A"))
    _repair(g, {"U": _U, **walls})
    assert sorted(lb.at for lb in g.labels) == sorted([_A, _B])


def test_dry_run_counts_and_changes_nothing():
    """A non-ship build: the cut is counted, the geometry and score untouched."""
    g = _geom([_A, _B])
    before = list(g.wires)
    calls = []
    counts = repair_own_member_body_runs(
        g, ref_bboxes={"U": _U}, net_members={"A": {"R", "U"}}, pin_tips=_TIPS,
        net_pins={"A": set(_TIPS)}, pin_outward=_OUT, dry_run=True,
        score=lambda: calls.append(1) or (0, 0, 0, 0))
    assert counts == {"detour": 0, "label": 0, "kept": 0, "pending": 1}
    assert g.wires == before and calls == []
