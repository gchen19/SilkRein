"""Phase 17 D2 — relative-to-pin placement anchors.

A relative anchor places a companion (a decap) tight against a named pad of an
anchor part (its IC power pin), so the recipe's "as close as possible to the
PMID pin" intent becomes a real placement. Tests cover: the constraint schema,
the pull-to-pin behaviour + its scorer violation, the rotated-frame offset math
(the SOIC 90/270 pad-rotation lesson), and the default-off byte-identical
guarantee.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import (
    _RelAnchor,
    _apply_relative_anchors,
    BoardPlacerConfig,
    place_board,
)
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.constraints import (
    Constraint,
    Constraints,
    ConstraintsSchemaError,
    load_constraints,
)

FIXTURE = (Path(__file__).parent / "datasets/hand_authored_references"
           / "bq25622_charger/spec.json")


def _circ():
    spec = json.loads(FIXTURE.read_text())
    spec["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
    return parse_spec(spec)


def _near_pad_dist(pl, comp, ic, pin) -> float:
    ic_pads = geom.pad_world_positions(
        ic, at=pl.positions[ic.ref], rot_deg=pl.rotations.get(ic.ref, ic.rotation_deg))
    comp_pads = geom.pad_world_positions(
        comp, at=pl.positions[comp.ref], rot_deg=pl.rotations.get(comp.ref, comp.rotation_deg))
    pad = ic_pads[pin]
    return min(math.hypot(x - pad[0], y - pad[1]) for x, y in comp_pads.values())


def _rel(ref, ic, pin, **kw):
    return Constraints(version=1, path=None, fixed={
        ref: Constraint(ref=ref, relative_to=ic, relative_pin=pin, **kw)})


# --- schema ----------------------------------------------------------------


def test_load_constraints_parses_relative_fields(tmp_path):
    p = tmp_path / "x.constraints.json"
    p.write_text(json.dumps({"version": 1, "fixed": [{
        "ref": "C1", "relative_to": "U1", "relative_pin": "18",
        "relative_offset_mm": [1.0, -0.5], "max_dist_mm": 1.5,
        "side": "near", "lock": False,
    }]}))
    cons = load_constraints(p)
    c = cons.get("C1")
    assert c.is_relative
    assert c.relative_to == "U1" and c.relative_pin == "18"
    assert c.relative_offset_mm == (1.0, -0.5)
    assert c.max_dist_mm == 1.5 and c.side == "near" and c.lock is False


def test_load_constraints_rejects_bad_side(tmp_path):
    p = tmp_path / "x.constraints.json"
    p.write_text(json.dumps({"version": 1, "fixed": [{
        "ref": "C1", "relative_to": "U1", "side": "sideways"}]}))
    with pytest.raises(ConstraintsSchemaError):
        load_constraints(p)


# --- pull-to-pin behaviour -------------------------------------------------


def test_relative_anchor_pulls_cap_to_pin():
    circ = _circ()
    by = {p.ref: p for p in circ.parts}
    base = place_board(circ)
    base_d = _near_pad_dist(base, by["C1"], by["U1"], "18")

    res = place_board(circ, constraints=_rel("C1", "U1", "18", max_dist_mm=2.5, lock=True))
    anch_d = _near_pad_dist(res, by["C1"], by["U1"], "18")

    # Dramatically closer, within budget, and no new courtyard overlaps or
    # constraint violations (the IC+cap pair is pinned, neighbours pushed off).
    assert anch_d < base_d - 3.0
    assert anch_d <= 2.5
    assert len(res.score.courtyard_overlaps) == 0
    assert len(res.score.constraint_violations) == 0
    assert res.report["relative_anchors_placed"] == ["C1"]


def test_relative_anchor_violation_when_budget_unsatisfiable():
    circ = _circ()
    # A 0.1 mm budget is physically impossible (the cap body can't sit inside the
    # IC), so the achieved distance exceeds it → a relative_anchor_violation.
    res = place_board(circ, constraints=_rel("C1", "U1", "18", max_dist_mm=0.1, lock=True))
    kinds = [v.kind for v in res.score.constraint_violations]
    assert "relative_anchor_violation" in kinds


def test_relative_anchor_soft_mode_no_overlap():
    circ = _circ()
    # Soft anchors seed tight then let the legalizer resolve — never overlapping.
    cons = Constraints(version=1, path=None, fixed={
        r: Constraint(ref=r, relative_to="U1", relative_pin=pin, lock=False)
        for r, pin in [("C1", "18"), ("C3", "17"), ("C4", "9"), ("C5", "2")]})
    res = place_board(circ, constraints=cons)
    assert len(res.score.courtyard_overlaps) == 0


def test_side_opposite_placed_near_not_flung():
    circ = _circ()
    by = {p.ref: p for p in circ.parts}
    base_d = _near_pad_dist(place_board(circ), by["C1"], by["U1"], "18")
    res = place_board(circ, constraints=_rel("C1", "U1", "18", side="opposite",
                                             lock=True, orient=True, face_pad="1"))
    # T1c (partial): an ``opposite``-side cap is no longer flung to a default grid
    # slot — it falls back to near-side pin-local packing (true backside B.Cu +
    # vias is deferred), so it joins the cluster far closer than the unconstrained
    # placer and is recorded as placed.
    assert "C1" in res.report["relative_anchors_placed"]
    assert _near_pad_dist(res, by["C1"], by["U1"], "18") < base_d
    assert len(res.score.courtyard_overlaps) == 0


# --- rotated-frame offset (the SOIC 90/270 lesson) -------------------------


def test_explicit_offset_lands_in_anchor_rotated_frame():
    circ = _circ()
    by = {p.ref: p for p in circ.parts}
    ic = by["U1"]
    comp = by["C1"]
    half = {p.ref: geom.courtyard_half_extents(p) for p in circ.parts}
    cfg = BoardPlacerConfig()

    for ic_rot in (0.0, 90.0, 270.0):
        positions = {"U1": (10.0, 10.0)}
        rotations = {"U1": ic_rot, "C1": 0.0}
        anchor = _RelAnchor(ref="C1", ic_ref="U1", pin="18",
                            offset=(3.0, 0.0), max_dist_mm=None, side="near", lock=True)
        _apply_relative_anchors([anchor], by, positions, rotations, half, cfg)
        pad = geom.pad_world_positions(ic, at=(10.0, 10.0), rot_deg=ic_rot)["18"]
        # offset (3,0) rotated into the IC's *real* y-down frame (F1: R(-ic_rot),
        # the convention pad_world_positions / pcbnew use — the old CCW R(+ic_rot)
        # y-mirrored it at 90/270).
        r = math.radians(-ic_rot)
        ex = pad[0] + 3.0 * math.cos(r)
        ey = pad[1] + 3.0 * math.sin(r)
        got = positions["C1"]
        assert got[0] == pytest.approx(ex, abs=1e-6)
        assert got[1] == pytest.approx(ey, abs=1e-6)


# --- T1a/T1b: pin-local edge-normal anchor + side-by-side lanes ------------


def test_pin_local_anchor_hugs_pin_and_lands_orthogonal():
    circ = _circ()
    by = {p.ref: p for p in circ.parts}
    # A single oriented decap on PMID pin 17 (recipe-style: orient + face_pad).
    # The pin-local anchor hugs the pin pad along the IC edge normal, far closer
    # than the old whole-courtyard radial, and lands at a clean 0/90 angle.
    base_d = _near_pad_dist(place_board(circ), by["C3"], by["U1"], "17")
    cons = Constraints(version=1, path=None, fixed={
        "C3": Constraint(ref="C3", relative_to="U1", relative_pin="17",
                         max_dist_mm=2.0, lock=True, orient=True, face_pad="1")})
    res = place_board(circ, constraints=cons)
    d = _near_pad_dist(res, by["C3"], by["U1"], "17")
    assert d < base_d - 1.0                           # hugs the pin, far closer
    assert d <= 2.0                                   # within its datasheet budget
    rot = res.rotations["C3"] % 90
    assert min(rot, 90 - rot) < 1e-6                  # edge-normal ⇒ orthogonal
    assert len(res.score.courtyard_overlaps) == 0
    assert len(res.score.constraint_violations) == 0


def test_same_pin_caps_lane_side_by_side_without_overlap():
    circ = _circ()
    by = {p.ref: p for p in circ.parts}
    # C1 (order 0) and C2 (order 1) both decouple VBUS pin 18. They must sit side
    # by side, not collinear-on-top-of-each-other. Hard anchors so the legalizer
    # can't paper over a colliding placement by pushing them apart — the no-overlap
    # has to come from the lane layout (T1b) itself.
    cons = Constraints(version=1, path=None, fixed={
        "C1": Constraint(ref="C1", relative_to="U1", relative_pin="18",
                         max_dist_mm=1.0, lock=True, orient=True, face_pad="1",
                         relative_order=0),
        "C2": Constraint(ref="C2", relative_to="U1", relative_pin="18",
                         max_dist_mm=1.0, lock=True, orient=True, face_pad="1",
                         relative_order=1)})
    res = place_board(circ, constraints=cons)
    assert len(res.score.courtyard_overlaps) == 0     # the collision T1b prevents
    # both hug the pin; order-0 (C1) keeps the escape line (the nearer lane).
    d1 = _near_pad_dist(res, by["C1"], by["U1"], "18")
    d2 = _near_pad_dist(res, by["C2"], by["U1"], "18")
    assert d1 <= d2 + 1e-6
    assert d1 <= 2.0


# --- default-off byte-identical -------------------------------------------


def test_no_relative_constraints_is_byte_identical():
    circ = _circ()
    base = place_board(circ)
    # Empty constraints and an absolute-only anchor must not engage the relative
    # machinery — positions identical to the unconstrained placer.
    empty = place_board(circ, constraints=Constraints(version=1, path=None, fixed={}))
    assert empty.positions == base.positions
    assert empty.report["relative_anchors_placed"] == []
    assert empty.report["relative_anchors"] == {}


def test_absolute_anchor_unaffected_by_relative_machinery():
    circ = _circ()
    cons = Constraints(version=1, path=None, fixed={
        "U1": Constraint(ref="U1", x_mm=20.0, y_mm=20.0, lock=True)})
    res = place_board(circ, constraints=cons)
    assert res.positions["U1"] == (20.0, 20.0)
    assert res.report["relative_anchors_placed"] == []
