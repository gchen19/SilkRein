"""SR-829 — the least-penetration axis is a discontinuous branch. Measured: the
corpus never goes near the cliff, so the branch is a MONITORED hazard, not a
live defect.

``_project_nonoverlap`` resolves an overlap along the axis of least penetration:

    if pen_x < pen_y:      # placement.py

That is a hard branch on a continuous quantity, and SR-829 demonstrates it with a
constructed exact tie: two equal 6x6 bodies where a **1 nanometre** seed change
flips "stacked vertically" into "side by side".

⚠ **The branch is DETERMINISTIC** — an exact tie consistently takes Y. The defect
is *sensitivity*, not nondeterminism. That distinction kills the issue's cheapest
proposed fix: a tie-break inside an epsilon band does not remove the cliff, it
relocates it to the band edge. Only the continuous blend, or a declared axis,
actually removes it — and both change EVERY resolution, not a rare tie.

## Why that rewrite is not justified today

Census over the **whole routine corpus — 101 fixtures, 237,887 material
resolutions** (widened from the original 8 / 51,556, which is the scope caveat
this file used to carry):

    material |pen_x - pen_y| < 1e-9 :   0 fixtures
    material |pen_x - pen_y| < 1e-6 :   0 fixtures
    material |pen_x - pen_y| < 1e-3 :   3 fixtures
    material global minimum          :  6.477e-05 mm

    closest:  mcu_quad_decoupling  U1 x C4  pen = (8.6654, 8.6654)
              back_to_back_fet     Q1 x Q2  gap 3.788e-04
              opamp_noninverting   U1 x Cvp gap 5.893e-04

A ULP at ~100 mm is ~1.4e-14 mm. The closest real resolution sits ~4.6e9 ULPs
from a tie, so **no float-level perturbation can flip any resolution in the
corpus** — the issue's premise ("any upstream change that perturbs a seed by a
float ULP can flip a part") does not hold. Widening 8 -> 101 found **nothing
closer**: the minimum is the same `mcu_quad_decoupling` pair, so the original
sample was not lucky.

## ⚠ "material" is load-bearing — the naive metric measures the wrong thing

`min |pen_x - pen_y|` over ALL resolutions is **not** the defect predicate. At
the tail of the solver's convergence both penetrations decay together toward
zero, so their difference is tiny because *both* are tiny, not because they are
equal and large. On `tps546c25` that reads:

    C6 x C7   pen_x = 8.9e-11 -> 4.5e-11 -> 2.2e-11 -> ... -> 1.8e-13
              pen_y = 3.6e-15  (constant)
              naive |pen_x - pen_y| = 1.066e-14 mm

which is five orders BELOW this gate's floor — and it is harmless: flipping the
axis there moves a part by 1e-11 mm. The earlier version of this monitor used
the naive metric and passed only because its two fixtures happen not to reach
that tail; on `tps546c25` it would have failed for a reason that is not SR-829.
So a resolution counts only when **both** penetrations exceed
``_MATERIAL_MM`` — an overlap big enough that which axis resolves it is
visible in the layout.

So this gate MONITORS the hazard instead of paying a corpus rebase for it. It
fails if a fixture ever resolves close enough to a tie that the cliff becomes
reachable — at which point SR-829 becomes live and the blend earns its blast
radius.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import kicad_mcp.authoring.sch_gd.layer1_geometry.placement as P

_BASE = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"

#: Well above ULP scale (~1e-14 mm at sheet coordinates) and ~65x below the
#: measured minimum (6.477e-05 mm), so this trips on a real approach to the
#: cliff, not on noise.
_TIE_FLOOR_MM = 1e-6

#: Both penetrations must exceed this for a resolution to be counted. See the
#: header: without it the metric reads the solver's convergence tail, where the
#: two penetrations are equal because both are ~1e-11 mm and the axis choice is
#: invisible. 0.01 mm is two orders below the smallest material overlap in the
#: corpus (0.0935 mm, tps65263 R10 x R9) and nine orders above the tail.
_MATERIAL_MM = 0.01


def counts(pen_x: float, pen_y: float) -> bool:
    """Is this pair's overlap big enough that WHICH axis resolves it matters?

    Pure, so the predicate is testable without a solve — which is the point:
    it is the predicate, not the census plumbing, that was wrong before.
    """
    return min(pen_x, pen_y) > _MATERIAL_MM


def _census(fx: str) -> tuple[int, float]:
    """``(resolutions, min |pen_x - pen_y|)`` for one fixture's real solve."""
    p = _BASE / fx / "spec.json"
    if not p.exists():
        pytest.skip("hand_authored_references corpus not available")
    orig = P._project_nonoverlap
    seen = {"n": 0, "min": float("inf")}

    def patched(pos, nodes, pad):
        refs = list(pos)
        for i in range(len(refs)):
            ra = refs[i]
            for j in range(i + 1, len(refs)):
                rb = refs[j]
                hax, hay = nodes[ra].half
                hbx, hby = nodes[rb].half
                pen_x = (hax + hbx + pad) - abs(pos[rb][0] - pos[ra][0])
                pen_y = (hay + hby + pad) - abs(pos[rb][1] - pos[ra][1])
                if pen_x <= 0 or pen_y <= 0:
                    continue
                if nodes[ra].fixed and nodes[rb].fixed:
                    continue
                if not counts(pen_x, pen_y):
                    continue
                seen["n"] += 1
                seen["min"] = min(seen["min"], abs(pen_x - pen_y))
        return orig(pos, nodes, pad)

    P._project_nonoverlap = patched
    try:
        from kicad_mcp.authoring.sch_gd.glue import _run_once
        _run_once(json.loads(p.read_text()))
    finally:
        P._project_nonoverlap = orig
    return seen["n"], seen["min"]


#: The three fixtures the corpus-wide census puts CLOSEST to the cliff, plus the
#: two the monitor already watched. Deliberately the near ones rather than a
#: broad sample: a monitor is only as useful as its worst case, and these are
#: it. All five are under 3 s; the corpus-wide sweep is not something to pay for
#: on every run, and the header records its result.
@pytest.mark.parametrize("fx", ["mcu_quad_decoupling", "back_to_back_fet",
                                "opamp_noninverting", "i2c_pullup_pair",
                                "flasher_astable"])
def test_the_corpus_never_resolves_near_the_least_penetration_tie(fx):
    """The monitor. If this fails, a fixture now resolves close enough to
    ``pen_x == pen_y`` that a float-scale perturbation could flip the axis —
    SR-829 has become live and the continuous blend is worth its blast radius."""
    n, gap = _census(fx)
    assert n > 0, f"{fx}: no overlap resolutions observed — the probe measured nothing"
    assert gap > _TIE_FLOOR_MM, (
        f"{fx}: an overlap resolved with |pen_x - pen_y| = {gap:.3e} mm, inside "
        f"the {_TIE_FLOOR_MM:.0e} mm floor. The least-penetration cliff is now "
        f"reachable — see SR-829; an epsilon tie-break will NOT fix it (it moves "
        f"the discontinuity to the band edge), the blend or a declared axis will."
    )


# --- the predicate itself, without a solve ---------------------------------

def test_the_convergence_tail_does_not_count_as_a_near_tie():
    """The bug the corpus-wide census exposed in this very monitor.

    `tps546c25`'s C6 x C7 resolves with pen_x decaying 8.9e-11 -> 1.8e-13 while
    pen_y sits at 3.6e-15: their DIFFERENCE is 1.066e-14 mm, five orders below
    `_TIE_FLOOR_MM`, so the naive metric screams. It is harmless — flipping the
    axis moves a part by 1e-11 mm. A predicate that fires here would be a
    predicate for "the solver converged", not for SR-829.
    """
    assert not counts(8.945733043219661e-11, 3.552713678800501e-15)
    assert not counts(1.8474111129762605e-13, 3.552713678800501e-15)


def test_a_material_near_tie_does_count():
    """The real one: `mcu_quad_decoupling` U1 x C4, an 8.67 mm overlap that
    resolves 6.477e-05 mm from a tie. This is what the monitor is for."""
    assert counts(8.6654, 8.6654)
    assert counts(0.0972, 0.0935)      # tps65263 R10 x R9 — the smallest material pair


def test_the_material_floor_sits_between_the_two_regimes():
    """Pinned so the threshold cannot drift into either regime unnoticed: it has
    to stay far above the convergence tail (~1e-11) and far below the smallest
    real overlap the corpus resolves (0.0935 mm)."""
    assert 1e-9 < _MATERIAL_MM < 0.0935
    assert not counts(_MATERIAL_MM, _MATERIAL_MM)      # boundary is exclusive
    assert counts(_MATERIAL_MM * 1.001, _MATERIAL_MM * 1.001)


def test_one_material_axis_is_not_enough():
    """A pair deeply overlapped on one axis and barely on the other is NOT a
    near-tie candidate — the axis choice there is unambiguous, and counting it
    would let a large `|pen_x - pen_y|` mask a genuinely close pair."""
    assert not counts(12.0, 1e-9)


def test_the_branch_is_deterministic_at_an_exact_tie():
    """The distinction the issue's fallback misses: at an EXACT tie the branch
    is not ambiguous, it consistently takes Y. So there is nothing
    nondeterministic to fix — only a sensitivity, which an epsilon band
    relocates rather than removes."""
    nodes = {"A": P.PlaceNode(pos=(0.0, 0.0), half=(3.0, 3.0)),
             "B": P.PlaceNode(pos=(4.0, 4.0), half=(3.0, 3.0))}
    pos = {r: [n.pos[0], n.pos[1]] for r, n in nodes.items()}
    P._project_nonoverlap(pos, nodes, 2.54)
    first = {r: tuple(v) for r, v in pos.items()}
    for _ in range(5):
        pos2 = {r: [n.pos[0], n.pos[1]] for r, n in nodes.items()}
        P._project_nonoverlap(pos2, nodes, 2.54)
        assert {r: tuple(v) for r, v in pos2.items()} == first, (
            "the exact-tie resolution is no longer repeatable")
