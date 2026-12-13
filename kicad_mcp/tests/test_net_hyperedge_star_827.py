"""SR-827 — a net is a HYPEREDGE, not a declaration-order chain.

``solve_layout``'s spring graph modelled each net as a chain in node-list order
(``glue.py``: ``a, b = refs[i], refs[i + 1]``). A net has no inherent linear
order, so that encodes the JSON's node order as graph SHAPE: a 6-node GND net
becomes a path graph whose form carries no design meaning.

⚠ **The shipped emit was already order-invariant, and that matters for how this
issue is scoped.** ``_run_once`` calls ``canonicalize_spec_order`` at entry
precisely because "node order IS the spring-chain topology". Measured over 8
fixtures (``i2c_pullup_pair lmr33630 flasher_astable mcu_quad_decoupling
wheatstone_bridge lt3045 tps25810 bus_with_third_consumer``), shuffling net-node,
net and part order gives byte-identical emits every time. The issue's headline
evidence (720 permutations -> 541 layouts) was measured by probing
``solve_layout`` DIRECTLY, upstream of that canonicalization, and its second
cited site (``place_residual``) has no callers anywhere in the tree.

So this is a MODELLING fix, not a determinism fix. What it buys is removing the
reason the ``decap_anchor`` compensating heuristic exists — that lever's own note
names the chain as the cause ("the high-fan-out GND net spreads decaps along the
IC side").
"""
from __future__ import annotations

import itertools
import json
import math
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.layer1_geometry.placement import (
    PlaceNode,
    hyperedge_star_pairs,
    net_star_hub,
    solve_layout,
)
from kicad_mcp.authoring.sch_gd.serialize import serialize

_BASE = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"

# 1 IC + 3 decaps + 1 resistor. The resistor's DIFFERENT half-size is
# load-bearing: with interchangeable parts the solver is symmetric and the chain
# looks invariant, which is how a probe of this can pass while measuring nothing.
_REFS = ["U1", "C1", "C2", "C3", "R1"]
_HALF = {"U1": (6.0, 6.0), "R1": (1.0, 2.5),
         "C1": (1.2, 1.2), "C2": (1.2, 1.2), "C3": (1.2, 1.2)}
_PINS = {"U1": 8, "R1": 2, "C1": 2, "C2": 2, "C3": 2}


def _nodes():
    return {r: PlaceNode(pos=(0.0, 0.0), half=_HALF[r], fixed=False) for r in _REFS}


def _chain(order):
    return [(order[i], order[i + 1], 1.0) for i in range(len(order) - 1)]


def _star(order):
    return [(a, b, 1.0) for a, b in hyperedge_star_pairs(list(order), _PINS)]


def _layouts(mk):
    seen, base = set(), solve_layout(_nodes(), mk(sorted(_REFS)), [])
    worst = 0.0
    for perm in itertools.permutations(_REFS):
        p = solve_layout(_nodes(), mk(list(perm)), [])
        seen.add(tuple(sorted((r, round(p[r][0], 2), round(p[r][1], 2)) for r in _REFS)))
        worst = max(worst, *(math.dist(p[r], base[r]) for r in _REFS))
    return len(seen), worst


# --- the defect, and that the star removes it -------------------------------

def test_the_chain_makes_the_layout_depend_on_declaration_order():
    """The defect, reproduced on the raw solver. If this ever reports 1, the
    chain has stopped being order-sensitive and SR-827's premise is gone."""
    n, worst = _layouts(_chain)
    assert n > 1, f"chain produced a single layout over 120 permutations ({worst=})"
    assert worst > 1.0, f"chain worst positional delta collapsed to {worst:.2f} mm"


def test_the_star_is_exactly_order_invariant():
    """Not 'less sensitive' — ONE layout, zero delta, over every permutation."""
    n, worst = _layouts(_star)
    assert n == 1, f"star produced {n} distinct layouts; it must be order-invariant"
    assert worst == pytest.approx(0.0, abs=1e-9)


def test_the_star_strictly_beats_the_chain_on_the_same_probe():
    """The comparison the issue asks for, as one assertion."""
    cn, cw = _layouts(_chain)
    sn, sw = _layouts(_star)
    assert (sn, sw) == (1, pytest.approx(0.0, abs=1e-9))
    assert cn > sn and cw > sw


# --- the hub is deterministic ------------------------------------------------

def test_the_hub_is_the_highest_pin_count_member_and_ties_break_by_name():
    assert net_star_hub(["C1", "U1", "C2"], _PINS) == "U1"
    assert net_star_hub(["C2", "C1", "U1"], _PINS) == "U1"      # order-invariant
    assert net_star_hub(["C1", "C2"], {"C1": 2, "C2": 2}) == "C1"   # tie -> name
    assert net_star_hub(["U1"], _PINS) is None                  # <2 members


def test_star_pairs_are_order_invariant():
    a = hyperedge_star_pairs(["C1", "U1", "C2"], _PINS)
    b = hyperedge_star_pairs(["C2", "C1", "U1"], _PINS)
    assert a == b == [("U1", "C1"), ("U1", "C2")]


# --- the lever ---------------------------------------------------------------

def _spec(fx):
    p = _BASE / fx / "spec.json"
    if not p.exists():
        pytest.skip("hand_authored_references corpus not available")
    return json.loads(p.read_text())


def _ship(spec, **kw):
    r = _run_once(spec, **kw)
    return serialize(r.geometry, r.parts, r.catalog,
                     driven_power_nets=r.driven_power_nets)


@pytest.mark.parametrize("fx", ["i2c_pullup_pair", "flasher_astable"])
def test_lever_off_is_byte_identical_with_a_live_control(fx):
    """Default OFF ⇒ the plain default emit, byte for byte. The second assertion
    is the CONTROL: without it this would pass even if the lever were inert."""
    spec = _spec(fx)
    base = _ship(spec)
    assert base == _ship(spec, net_hyperedge_star=False)
    assert base != _ship(spec, net_hyperedge_star=True), (
        "net_hyperedge_star no longer changes the emit — the equality above has "
        "stopped proving anything")


def test_the_shipped_emit_is_already_order_invariant():
    """Why this ships as a MODELLING lever and not a determinism fix: the
    production path canonicalizes at entry, so the chain's order sensitivity
    never reaches an emitted sheet. Measured on 8 fixtures; one is pinned here."""
    import random
    spec = _spec("i2c_pullup_pair")
    canon = _ship(spec)
    rng = random.Random(0)
    for _ in range(4):
        s = json.loads(json.dumps(spec))
        for n in s.get("nets", []):
            rng.shuffle(n["nodes"])
        rng.shuffle(s["nets"])
        rng.shuffle(s["parts"])
        assert _ship(s) == canon, (
            "the shipped emit is order-DEPENDENT — canonicalize_spec_order has "
            "regressed, and SR-827 stops being merely a modelling issue")


def test_the_star_does_NOT_close_the_832_census_and_that_is_expected():
    """⚠ The boundary of this issue, asserted so nobody assumes SR-827 closed the
    lane.

    ``test_sch_gd_placement_order.py::test_solve_layout_node_order_independent``
    (SR-832, strict-xfail known-red since SR-2161) permutes the **node dict insertion order** with
    a FIXED, already-star-shaped edge list. Its sensitivity therefore lives in
    ``_project_nonoverlap``'s in-place Gauss-Seidel sweep (SR-828) and the
    least-penetration branch (SR-829) — not in spring topology.

    SR-827 is an edge-CONSTRUCTION defect in ``glue.py``: the chain makes a net's
    spring topology a function of node declaration order. The SR-832 gate hands
    ``solve_layout`` its edges directly, so it cannot observe SR-827 at all.

    Measured on that gate's own toy, 720 node-order permutations:

        fixed edges (the gate's)   50 distinct layouts, worst 34.78 mm
        star edges                 51 distinct layouts, worst 29.52 mm

    Essentially unchanged — the star does not help, and marginally hurts the
    count. `.github/ci_deselect.py` records the same conclusion from the other
    direction: "SR-828 alone DOES clear this census ... with no help from SR-827 or
    SR-829."

    This test pins that boundary. If the star ever DOES collapse this census,
    the shared understanding has changed and the deselect note needs revisiting.
    """
    import itertools

    toy = {"U1": PlaceNode(pos=(100.0, 100.0), half=(12.0, 9.0)),
           "C1": PlaceNode(pos=(93.0, 96.0), half=(2.5, 3.5)),
           "C2": PlaceNode(pos=(106.0, 95.0), half=(2.5, 3.5)),
           "C3": PlaceNode(pos=(94.0, 105.0), half=(2.5, 3.5)),
           "R1": PlaceNode(pos=(100.0, 92.0), half=(1.5, 4.0))}
    pins = {"U1": 8, "C1": 2, "C2": 2, "C3": 2, "R1": 2}
    star = [(a, b, 1.0) for a, b in hyperedge_star_pairs(list(toy), pins)]

    def run(order):
        nodes = {r: PlaceNode(pos=toy[r].pos, half=toy[r].half) for r in order}
        out = solve_layout(nodes, list(star), [], iters=120, settle_iters=40)
        return tuple(sorted((r, round(x, 6), round(y, 6))
                            for r, (x, y) in out.items()))

    distinct = {run(p) for p in itertools.permutations(toy)}
    assert len(distinct) > 1, (
        "the star now collapses the SR-832 node-order census — SR-827 was NOT "
        "expected to do that (see .github/ci_deselect.py). Re-measure the lane "
        "and update the deselect note before treating this as a win.")
