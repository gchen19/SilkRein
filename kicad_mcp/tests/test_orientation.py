"""Phase 17 E2 — connection-aware orientation of relative anchors.

A relative anchor with ``orient`` set rotates the companion so its ``face_pad``
points at the IC pin (a *pad* faces the pin, not the cap's side), shortening the
pin→pad run and the hot-loop trace. Default off ⇒ byte-identical. The D3 compiler
turns it on for recipe companions (``face_pad`` = the companion's pad on the
anchor net), which roughly triples the recipe's hot-loop-inductance win.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.pcb.board_placer import place_board
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, compare_grades, compile_recipes, grade_recipe_compliance,
    library_recipe,
)
from kicad_mcp.constraints import Constraint, Constraints

FIXTURE = (Path(__file__).parent / "datasets/hand_authored_references"
           / "bq25622_charger/spec.json")


def _spec() -> dict:
    spec = json.loads(FIXTURE.read_text())
    spec["board"] = {"layers": 4, "fab_profile": "jlcpcb_4layer"}
    return spec


def _pad_to_pin(pl, by, comp_ref, comp_pad, ic_ref, ic_pin) -> float:
    ic = by[ic_ref]; comp = by[comp_ref]
    ip = geom.pad_world_positions(ic, at=pl.positions[ic_ref],
                                  rot_deg=pl.rotations.get(ic_ref, ic.rotation_deg))
    cp = geom.pad_world_positions(comp, at=pl.positions[comp_ref],
                                  rot_deg=pl.rotations.get(comp_ref, comp.rotation_deg))
    return math.hypot(cp[comp_pad][0] - ip[ic_pin][0], cp[comp_pad][1] - ip[ic_pin][1])


def _anchor(ref, ic, pin, *, orient, face_pad=None):
    return Constraints(version=1, path=None, fixed={
        ref: Constraint(ref=ref, relative_to=ic, relative_pin=pin, lock=True,
                        orient=orient, face_pad=face_pad)})


# --- placer-level orientation ----------------------------------------------


def test_orient_faces_net_pad_at_pin():
    # C3 pad 1 is on PMID (U1.17). Orienting C3 with face_pad="1" rotates it so
    # that pad faces the pin → pad 1 is nearer to U1.17 than the GND pad (2). The
    # un-oriented cap keeps its default angle.
    circ = parse_spec(_spec())
    by = {p.ref: p for p in circ.parts}
    plain = place_board(circ, constraints=_anchor("C3", "U1", "17", orient=False))
    orient = place_board(circ, constraints=_anchor("C3", "U1", "17", orient=True, face_pad="1"))
    d_net = _pad_to_pin(orient, by, "C3", "1", "U1", "17")
    d_gnd = _pad_to_pin(orient, by, "C3", "2", "U1", "17")
    assert d_net < d_gnd                               # the net pad faces the pin
    assert orient.rotations["C3"] != by["C3"].rotation_deg
    assert plain.rotations["C3"] == by["C3"].rotation_deg


def test_orient_default_off_is_byte_identical():
    # No relative anchors ⇒ the orientation path never runs ⇒ identical placement.
    circ = parse_spec(_spec())
    a = place_board(circ)
    b = place_board(circ)
    assert a.positions == b.positions and a.rotations == b.rotations
    # an orient=False relative anchor leaves the companion's rotation untouched.
    by = {p.ref: p for p in circ.parts}
    r = place_board(circ, constraints=_anchor("C3", "U1", "17", orient=False))
    assert r.rotations["C3"] == by["C3"].rotation_deg


# --- compiler wiring -------------------------------------------------------


def test_compiler_sets_orient_and_face_pad():
    comp = compile_recipes(parse_spec(_spec()), ["bq25622"])
    c3 = comp.constraints.fixed["C3"]
    assert c3.orient is True
    # C3's pad on PMID is pad 1 (per the fixture nets) → that's the face pad.
    assert c3.face_pad == "1"


# --- end-to-end grade improvement ------------------------------------------


def test_orientation_improves_hot_loop_grade(tmp_path):
    spec = _spec()
    circ = parse_spec(spec)
    bound = bind_recipe(circ, library_recipe("bq25622"))[0]
    r = build_project(spec, tmp_path / "r", project_name="bq",
                      place_board=True, layout_recipes=["bq25622"])
    # SR-1349 — the control is the SHIPPED default. It used to pin
    # `infer_decouples=False`, the pre-SR-1230 cascade, which is a board no user
    # receives; the anti-Goodhart gate is supposed to ask about the unconstrained
    # build, so the pin could only lock in the wrong answer.
    b = build_project(spec, tmp_path / "b", project_name="bq", place_board=True)
    cmp = compare_grades(grade_recipe_compliance(r["files"]["pcb"], bound, circ),
                         grade_recipe_compliance(b["files"]["pcb"], bound, circ))
    assert cmp.beats_baseline
    # The recipe board is stitched and the bare one is not, so the raw loop sums
    # are not like-for-like (SR-1347) — the recipe's caps carry MEASURED cap→via
    # distances while the bare board's are the 0.5 mm assumption. Compare what
    # placement controls: 4.1594 vs 5.0708 nH here (+18.0 %).
    assert cmp.return_path_provenance == ("via", "on_layer"), cmp.to_dict()
    assert cmp.placement_inductance_improved, cmp.to_dict()
    #
    # The old bar was `inductance_reduction_pct > 15.0`, calibrated as "orientation
    # lifts the reduction from the un-oriented ~13 % to ~20 %" against the pinned
    # control. That calibration does not survive the control change and there is no
    # cheap un-oriented arm to re-derive it from (orientation is compiler-derived
    # from `relative` anchors, not recipe-declared), so the ratio is replaced by an
    # ABSOLUTE bound on the arm under test — the durable form (SR-1323, SR-1343).
    assert cmp.hot_loop_placement_inductance_nh[0] <= 4.6, cmp.to_dict()
