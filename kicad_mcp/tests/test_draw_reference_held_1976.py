"""SR-1976 — the part a ``draw`` entry is MEASURED FROM is held where it stood.

A ``place`` followed its reference to the pose the decoupler gave it (SR-1858) and
said so; ``legibility_refine`` — the last cap-owning actor — then nudged that
reference up to 19 mm and the placed part stayed behind. ``place J2 above C2,
gap 5.08`` shipped J2 12.7 mm to the LEFT of C2, record ``posed`` / ``followed
C2 to its posed position``, ``leader_moved.to`` a spot C2 no longer stood on, no
warning. The reference had no ``place`` of its own, so nothing froze it: the
user-posed set was only the parts a pose PLACED.

The same hole under a chain was worse. A chain anchored on a decoupler-posed cap
drew its run from the anchor pin, the decap eviction and the refine then walked
the cap off the wire, and the net shipped open.

Both are one rule now: what an entry is measured from — a ``place``'s reference,
a chain's anchor part — is held like a posed part (SR-1853), and the free caps are
spread off it rather than it off them.
"""
from __future__ import annotations

import copy
import json
import shutil
from dataclasses import dataclass
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd.diagnostics import Diagnostics
from kicad_mcp.authoring.sch_gd.draw_report import (
    _entries,
    build_draw_report,
    draw_report_warnings,
)
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.layer2_templates.decoupler import (
    _spread_decoupler_caps,
    _spread_decoupler_caps_around,
)
from kicad_mcp.authoring.sch_gd.verification import netlist as N

# U1 with two bypass caps (C1, C2) on VDD/GND, J1 on the rails, J2 on U1's two
# signals. The decoupler poses both caps before any ``draw`` entry runs.
_BASE = Path(__file__).parent / "datasets" / "draw_corpus" / "decap_posed_held_1853" / "spec.json"

# J2's origin from C2's, mm, for each side at gap 0 — the offset glue resolves
# for this pair of ink boxes; the gap adds along the side's axis.
_AT_GAP_0 = {"left": (-3.81, -1.27), "right": (7.62, -1.27), "above": (2.54, -7.62)}
_STEP = {"left": (-1.0, 0.0), "right": (1.0, 0.0), "above": (0.0, -1.0)}
# The issue's table: six rows where C2 moved after the follow (1.3 – 19.1 mm on
# main), then the three where it happened not to.
_ROWS = [("left", 5.08), ("left", 10.16), ("left", 12.7), ("right", 12.7),
         ("above", 12.7), ("above", 5.08),
         ("right", 5.08), ("right", 10.16), ("above", 10.16)]


def _run(draw, spec=None):
    spec = copy.deepcopy(spec or json.loads(_BASE.read_text()))
    spec["board"] = {"name": "reference_held_1976"}
    spec["draw"] = draw
    diag = Diagnostics()
    return spec, _run_once(spec, diag=diag), diag


def _at(res, ref):
    p = res.parts[ref]
    return [round(p.at_mm[0], 2), round(p.at_mm[1], 2)], float(p.rotation_deg) % 360.0


def _pose(diag, i):
    return [r for r in diag.records if r.component == "user_pose"
            and r.subject == f"draw[{i}]"][-1]


def _holds(diag, ref):
    return [r for r in diag.records
            if r.component == "decoupler_decollide" and r.subject == ref]


@pytest.mark.parametrize("side,gap", _ROWS, ids=[f"{s}_{g}" for s, g in _ROWS])
def test_a_place_keeps_its_offset_from_a_recognizer_posed_reference(side, gap):
    spec, res, diag = _run([{"place": "J2", "relative_to": "C2", "side": side, "gap_mm": gap}])
    (c2x, c2y), c2rot = _at(res, "C2")
    (j2x, j2y), _rot = _at(res, "J2")
    (bx, by), (sx, sy) = _AT_GAP_0[side], _STEP[side]
    assert (round(j2x - c2x, 2), round(j2y - c2y, 2)) == \
        (round(bx + sx * gap, 2), round(by + sy * gap, 2)), (
        f"J2 at {(j2x, j2y)} is not {gap} mm {side} of C2 at {(c2x, c2y)}")
    # The record describes the sheet: the pose C2 was followed TO is the pose it
    # ships at, and the entry names it as what it is measured from.
    rec = _pose(diag, 0)
    assert rec.decision == "posed"
    assert rec.features["leader_moved"]["followed"] is True
    assert rec.features["leader_moved"]["to"] == [[c2x, c2y], c2rot]
    assert rec.features["reference"] == {"C2": [[c2x, c2y], c2rot]}
    assert [round(v, 2) for v in rec.features["placed"]["J2"][0]] == [j2x, j2y]
    # Held, said so, and clear of everything after the free cap was spread off it.
    held = _holds(diag, "C2")
    assert [(r.decision, r.rule) for r in held] == [("held", "user_pose_reference")], held
    report = build_draw_report(spec, diag)
    assert report["counts"]["declined"] == 0 and not report["anomalies"]
    assert not draw_report_warnings(report)


def test_the_fixture_has_a_mover_that_would_take_the_reference():
    """Without this the rows above pass vacuously: with no ``draw`` the cap
    passes move C2 off the decoupler's pose, and under the ``place`` they still
    run — on C1, the cap nothing is measured from."""
    _spec, _bare, bare_diag = _run([])
    posed = {}
    for r in bare_diag.records:          # no draw ⇒ no user_pose record; read the mover's
        if r.component == "legibility_refine" and r.subject in ("C1", "C2"):
            posed[r.subject] = r.decision
    assert posed.get("C2") == "nudged", posed
    _spec, res, diag = _run([{"place": "J2", "relative_to": "C2", "side": "above",
                              "gap_mm": 5.08}])
    assert not [r for r in diag.records
                if r.component == "legibility_refine" and r.subject == "C2"]
    moved = [r for r in diag.records if r.component == "decoupler_decollide"
             and r.subject == "(sheet)" and r.decision == "spread"]
    assert moved, "the free cap must still be spread off the held one"
    assert _at(res, "C1") != _at(res, "C2")


def test_the_reference_is_in_the_reports_held_set():
    """``result["draw"]["drift"]`` measures every held ref on the emitted sheet;
    the reference is one of them, so a mover that takes it again is loud."""
    spec, res, diag = _run([{"place": "J2", "relative_to": "C2", "side": "left",
                             "gap_mm": 12.7}])
    _rows, held = _entries(spec["draw"], list(diag.records))
    assert held["C2"] == tuple(_at(res, "C2")[0])
    assert [round(v, 2) for v in held["J2"]] == _at(res, "J2")[0]


def test_a_place_off_the_sheet_holds_nothing():
    _spec, _res, diag = _run([{"place": "J2", "relative_to": "sheet", "side": "left"}])
    rec = _pose(diag, 0)
    assert rec.decision == "posed" and "reference" not in rec.features
    assert not [r for r in diag.records if r.rule == "user_pose_reference"]


# --- the chain half: an anchor on a recognizer-posed cap ---------------------

def _top_bottom_supply_spec() -> dict:
    """The same toy with U1's VDD pin on its top edge and GND on its bottom, and
    no J1 — so the decoupler snaps both caps to U1 and lays them FLAT, which is
    the only way a cap pin has the horizontal outward axis a chain anchors on."""
    spec = json.loads(_BASE.read_text())
    sym = spec["_lib_symbols"]["TOY:CONS4"]
    vdd = '(pin power_in line (at -7.62 -2.54 0) (length 2.54) (name "VDD"'
    gnd = '(pin power_in line (at 7.62 -2.54 180) (length 2.54) (name "GND"'
    assert vdd in sym and gnd in sym
    spec["_lib_symbols"]["TOY:CONS4"] = (
        sym.replace(vdd, '(pin power_in line (at 0 7.62 270) (length 2.54) (name "VDD"')
           .replace(gnd, '(pin power_in line (at 0 -7.62 90) (length 2.54) (name "GND"'))
    spec["parts"] = [p for p in spec["parts"] if p["ref"] != "J1"]
    for net in spec["nets"]:
        net["nodes"] = [n for n in net["nodes"] if n[0] != "J1"]
    return spec


_ANCHORS = [("C2.1", 5.08), ("C1.1", 5.08), ("C2.1", 2.54), ("C1.1", 7.62), ("C2.2", 5.08)]


@pytest.mark.parametrize("pin,gap", _ANCHORS, ids=[f"{p}_{g}" for p, g in _ANCHORS])
def test_a_chains_run_still_reaches_its_recognizer_posed_anchor(pin, gap, tmp_path):
    """On main the cap passes moved the anchor cap after the chain had drawn off
    its pin: no wire ended on the pin in any of these, and four of the five
    shipped the rail open (the fifth was saved by a label)."""
    spec, res, diag = _run([{"anchor": pin, "chain": [{"gap_mm": gap}, {"label": True}]}],
                           _top_bottom_supply_spec())
    ref, pad = pin.split(".")
    rec = _pose(diag, 0)
    assert rec.decision == "posed", rec.rationale
    assert rec.features["reference"] == {ref: list(_at(res, ref))}
    tip = tuple(round(v, 2) for v in pin_world_position(res.parts[ref], pad, res.catalog))
    ends = {(round(x, 2), round(y, 2)) for w in res.geometry.wires for x, y in (w.a, w.b)}
    assert tip in ends, f"no wire ends on {pin} at {tip}"
    assert [(r.decision, r.rule) for r in _holds(diag, ref)] == \
        [("held", "user_pose_reference")]
    assert not draw_report_warnings(build_draw_report(spec, diag))
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH — netlist half not checked")
    nl, meta = N.emitted_netlist_kicadcli(res, tmp_path, "anchor_held", with_pro=True)
    assert meta["raw_net_count"] > 0, meta
    ok, diff = N.compare(nl, N.spec_netlist(spec))
    assert ok, json.dumps(diff, indent=1)


def test_a_chain_that_draws_nothing_holds_nothing():
    """``to`` a pin of a net the chain does not claim emits no wire and adopts
    nobody; there is nothing for a later move of the anchor to break."""
    _spec, _res, diag = _run([{"anchor": "J1.1", "chain": [{"gap_mm": 5.08}, {"to": "C2.1"}]}])
    rec = _pose(diag, 0)
    assert rec.decision == "posed" and "reference" not in rec.features
    assert not [r for r in diag.records if r.rule == "user_pose_reference"]


# --- the spread: a held cap is an obstacle, never a mover ---------------------

@dataclass(frozen=True)
class _P:
    at_mm: tuple


@pytest.mark.parametrize("free_at", [(0.0, 5.08), (0.0, -5.08), (2.54, 12.7),
                                     (-2.54, -12.7), (0.0, 0.0)])
def test_the_spread_moves_only_the_free_cap_off_a_fixed_one(free_at):
    parts = {"CF": _P((0.0, 0.0)), "CX": _P(free_at)}
    halves = {"CF": (2.0, 6.8), "CX": (2.0, 6.8)}
    n = _spread_decoupler_caps_around(parts, ["CX"], halves, frozenset({"CF"}))
    assert n == 1 and parts["CF"].at_mm == (0.0, 0.0)
    fx, fy = parts["CX"].at_mm
    assert abs(fx) >= 4.0 or abs(fy) >= 13.6, parts                  # boxes clear
    assert (fx == free_at[0]) != (fy == free_at[1]), parts           # one axis only
    assert fx * free_at[0] >= 0 and fy * free_at[1] >= 0, parts      # away, not through


def test_no_held_cap_is_exactly_the_old_spread_and_a_free_pair_clears_a_held_one():
    stacked = {"CA": _P((0.0, 0.0)), "CB": _P((0.0, 5.08))}
    halves = dict.fromkeys(("CA", "CB", "CH"), (2.0, 6.8))
    a, b = dict(stacked), dict(stacked)
    assert _spread_decoupler_caps(a, ["CA", "CB"], halves) == \
        _spread_decoupler_caps_around(b, ["CA", "CB"], halves, frozenset())
    assert a == b and a != stacked
    # a held cap in the middle of the stack: both free caps end clear of it AND
    # of each other, and it has not moved
    parts = {**stacked, "CH": _P((0.0, 2.54))}
    assert _spread_decoupler_caps_around(parts, ["CA", "CB"], halves, frozenset({"CH"}))
    assert parts["CH"].at_mm == (0.0, 2.54)
    refs = sorted(parts)
    for i, ra in enumerate(refs):
        for rb in refs[i + 1:]:
            (ax, ay), (bx, by) = parts[ra].at_mm, parts[rb].at_mm
            assert abs(ax - bx) >= 4.0 or abs(ay - by) >= 13.6, (ra, rb, parts)
