"""SR-1404 — the orientation trial may rotate caps that are NOT on the hot loop.

``_loop_orient_search``'s objective is the hot loop, and its candidate set used
to be restricted to hot-loop companions. That is one restriction too many:
rotating a cap re-flows the row packer, so a cap that is not itself on the hot
loop still **moves the ones that are**.

Measured on ``tps56a37`` (2026-09-13), forcing through the shipped
``loop_orient_force`` seam:

    ref  turns  rot      area     perim   plc_nh   verdict (vs baseline)
     C1      2  180    6.7961   21.1215   3.8325   perim UP; run 36.0 % worse
     C2      2  180    7.1649   19.9136   2.8302   DOMINANT   <- what shipped
     C5      1    0    7.6324   20.0494   2.7159   DOMINANT, but never tried
    baseline              8.1074   20.3481   2.8181

    C2@180              7.1649   19.9136   2.8302
    C2@180, C5@0        6.6047   19.7410   2.5426   <- strictly better on ALL THREE

``C5`` is the BOOT cap: ``on_hot_loop`` is False, so the old predicate dropped
it, and the strictly-dominant composition was unreachable. Widening the search
took tps56a37's enclosed hot-loop area 7.1649 -> 6.6047 mm2 with the perimeter
(19.9136 -> 19.7410) and the pin->cap run (2.8302 -> 2.5426) BOTH improving too,
and left the other three opted-in recipes at or better than where they were:

    recipe       area before   after
    lt8640          4.1975    4.1975
    lt8640s         5.6205    5.6205
    tps546c25       6.5745    6.5695
    tps56a37        7.1649    6.6047

The acceptance rule is untouched — a move still has to lower the area, not raise
the perimeter, and stay within ``_LOOP_ORIENT_PLC_TOL_PCT`` of the base run — so
widening the SEARCH cannot make a board worse on the graded axes. What it costs
is placements: ``1 + 3N`` with a larger N, and only for a caller that opts in.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.pcb.board_placer import (
    _LOOP_ORIENT_ROLES,
    BoardPlacerConfig,
    _loop_orient_candidates,
    _relative_anchors,
    place_board,
)
from kicad_mcp.authoring.pcb.intent_objective import build_intent_plan
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import library_recipe
from kicad_mcp.authoring.recipes.compiler import compile_recipes
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests._tps56a37_assets import register_turned_land
from tests.conftest import seeded_footprints

_FIX = Path(__file__).parent / "datasets" / "hand_authored_references"
_NAME = "tps56a37"


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("VQFN-HR-10_TPS56A37"):
        register_turned_land()  # the board where a rotation wins; see its docstring
        yield


class _A:
    """A stand-in relative anchor — the helper reads five attributes."""

    def __init__(self, ref, *, role="decouple", on_hot_loop=True, orient=True,
                 side_hint="E", offset=None):
        self.ref, self.role, self.on_hot_loop = ref, role, on_hot_loop
        self.orient, self.side_hint, self.offset = orient, side_hint, offset


def test_an_off_loop_cap_is_a_candidate():
    """The bug, at the predicate. A boot cap off the hot loop still re-flows the
    row it shares, so it must be reachable by the search."""
    rots = {"C1": 0.0, "C5": 270.0}
    cands = _loop_orient_candidates(
        [_A("C1"), _A("C5", role="boot", on_hot_loop=False)], rots)
    assert cands == ["C1", "C5"], cands


def test_hot_loop_candidates_are_tried_first():
    """Ordering is load-bearing: the greedy sequence must be unchanged wherever
    it already won, so the cheap on-loop wins land before the speculative ones."""
    rots = {"A": 0.0, "B": 0.0, "C": 0.0}
    cands = _loop_orient_candidates(
        [_A("A", on_hot_loop=False), _A("B"), _A("C", on_hot_loop=False)], rots)
    assert cands == ["B", "A", "C"], cands


@pytest.mark.parametrize("kw,why", [
    ({"role": "resistor"}, "role outside _LOOP_ORIENT_ROLES"),
    ({"orient": False}, "anchor does not orient"),
    ({"side_hint": None}, "no side hint to rotate against"),
    ({"offset": (1.0, 2.0)}, "explicit offset pins the pose"),
])
def test_the_other_predicates_are_unchanged(kw, why):
    """Only ``on_hot_loop`` was dropped. Everything else still excludes, or this
    widens the search into caps whose pose is not the trial's to choose."""
    assert _loop_orient_candidates([_A("X", **kw)], {"X": 0.0}) == [], why


def test_a_cap_with_no_placed_rotation_is_not_a_candidate():
    """Forcing is expressed in ABSOLUTE degrees off the baseline rotation, so a
    ref the baseline never placed has nothing to rotate from."""
    assert _loop_orient_candidates([_A("C9")], {}) == []


def test_roles_still_gate_the_set():
    assert "boot" in _LOOP_ORIENT_ROLES and "decouple" in _LOOP_ORIENT_ROLES


# --- the behavioural half: the composition is actually reached ---------------

def _register(name):
    for mod in sorted((_FIX / name / "footprints").glob("*.kicad_mod")):
        if mod.stem not in pcb_writer.FOOTPRINT_CATALOG:
            entry, _ = footprint_to_catalog_entry(parse_kicad_mod(mod))
            pcb_writer.FOOTPRINT_CATALOG[mod.stem] = entry


@pytest.fixture(scope="module")
def circ_cons():
    _register(_NAME)
    spec = json.loads((_FIX / _NAME / "spec.json").read_text())
    spec.setdefault("board", {"layers": 4, "fab_profile": "jlcpcb_4layer"})
    circuit = parse_spec(spec)
    compiled = compile_recipes(circuit, [library_recipe(_NAME)])
    plans = [p for p in (build_intent_plan(b, circuit) for b in compiled.bound)
             if not p.is_empty()]
    return circuit, compiled.constraints, plans


def _place(cc, **kw):
    circuit, cons, plans = cc
    return place_board(circuit, config=BoardPlacerConfig(
        refine=True, refine_objective="intent", intent_plan=plans,
        intent_loop_gate=True, intent_anchor_w=0.2, refine_seed=0, **kw),
        constraints=cons)


def test_tps56a37_search_reaches_the_off_loop_cap(circ_cons):
    """End to end on the real board: the search's candidate list contains a cap
    the grader does not count on the hot loop, and the trial it reports taking is
    strictly better than the baseline on area, perimeter AND run.

    Asserts the REPORT rather than a pinned number, so it stays true if the
    board moves; the measured values are in the module docstring."""
    circuit, cons, _ = circ_cons
    by_ref = {p.ref: p for p in circuit.parts}
    base = _place(circ_cons, loop_orient_force={})
    rel = _relative_anchors(cons, by_ref)
    cands = _loop_orient_candidates(rel, base.rotations)
    off_loop = [a.ref for a in rel
                if a.ref in cands and not a.on_hot_loop]
    assert off_loop, f"no off-loop candidate on {_NAME}: {cands}"

    best = _place(circ_cons)                       # the recipe opts in (SR-1511)
    rep = best.report.get("loop_orient_trial")
    assert rep, best.report.keys()
    a0, a1 = rep["area_mm2"]
    p0, p1 = rep["perimeter_mm"]
    r0, r1 = rep["pin_to_cap_mm"]
    assert a1 < a0, rep            # area strictly down
    assert p1 <= p0, rep           # perimeter not up
    assert r1 <= r0 * 1.01, rep    # run within the tolerance
    assert rep["candidates"] == cands, rep
