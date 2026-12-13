"""SR-1319 — enclosed loop AREA alone is a degenerate compactness measure.

`test_tps25810_genuine` reported that generic inferred decoupling packs a
TIGHTER input hot loop than the hand-written tps25810 recipe — 7.2313 vs
8.1937 mm², ~13 % better with no part-specific knowledge. The issue asked which
of two things was true: the recipe over-constrains the cluster, or the metric
flatters the generic build.

MEASURED: the metric flatters it. The loop quad is

    IC power pad -> cap power pad -> cap ground pad -> IC ground pad

from pad CENTRES, and area is **not monotone in distance**. A cap far from the
IC and roughly collinear with its power/ground pins encloses a long thin sliver
whose area is small. Perimeter separates the two, and on this board it does:

    area       recipe  8.1937   generic  7.2313      generic "wins"
    perimeter  recipe 24.0068   generic 27.1849      and is LONGER

Every placement-controlled term favours the recipe — bridge span 3.2486 vs
24.927 mm, placement inductance (both arms on one common idealised return, per
SR-1347) 37.5642 vs 73.0172 nH, companions in budget 2/5 vs 0/5, pours 1 vs 0.

So the recipe is right and, in the issue's own words, "the gate needs a second
dimension". `compare_grades` now reports `hot_loop_perimeter_mm` and
`loop_compact` — smaller area AND no worse perimeter — and `require_loop_area`
gates on compactness, so a sliver can no longer pass what is meant to be an
anti-Goodhart check.
"""
from __future__ import annotations

from types import SimpleNamespace

from kicad_mcp.authoring.recipes import compare_grades


def _grade(area, perim, *, ind=9.0, pours=1):
    """A minimal RecipeGrade stand-in — compare_grades only reads fields."""
    return SimpleNamespace(
        hot_loop_inductance_nh=ind, hot_loop_area_mm2=area,
        hot_loop_perimeter_mm=perim, pours_present=pours,
        hot_loop_return_provenance="via",   # SR-1351 renamed the values
        hot_loop_placement_inductance_nh=ind,
        bridge_span_mm=None, inductor_to_output_mm=None,
        companions_within_budget=0, companions_with_budget=0,
        companions_within_budget_or_floor=0, companions=[])


def test_a_sliver_wins_on_area_and_is_rejected_on_compactness():
    """The defect in one assertion. The 'baseline' has the larger area, so
    `loop_area_improved` is True — but its loop is SHORTER, i.e. the recipe arm
    got its smaller area by stretching. `loop_compact` says no."""
    cmp = compare_grades(_grade(7.2313, 27.1849), _grade(8.1937, 24.0068, ind=10.0),
                         require_loop_area=True)
    assert cmp.loop_area_improved is True          # area alone: "better"
    assert cmp.loop_perimeter_improved is False    # but longer
    assert cmp.loop_compact is False               # so: not more compact
    assert cmp.beats_baseline is False, cmp.to_dict()


def test_a_genuinely_tighter_loop_still_passes():
    """The null control — without it the test above would pass for a gate that
    rejects everything. Smaller on BOTH terms is accepted."""
    cmp = compare_grades(_grade(5.0, 18.0), _grade(8.1937, 24.0068, ind=10.0),
                         require_loop_area=True)
    assert cmp.loop_area_improved and cmp.loop_perimeter_improved
    assert cmp.loop_compact is True
    assert cmp.beats_baseline is True, cmp.to_dict()


def test_equal_perimeter_still_counts_as_compact():
    """Compactness requires perimeter NO WORSE, not strictly better — shrinking
    the area at constant perimeter is a real improvement."""
    cmp = compare_grades(_grade(5.0, 24.0068), _grade(8.1937, 24.0068, ind=10.0),
                         require_loop_area=True)
    assert cmp.loop_perimeter_improved is False
    assert cmp.loop_compact is True
    assert cmp.beats_baseline is True


def test_a_larger_area_is_never_compact():
    cmp = compare_grades(_grade(9.0, 10.0), _grade(8.1937, 24.0068, ind=10.0),
                         require_loop_area=True)
    assert cmp.loop_area_improved is False
    assert cmp.loop_compact is False


def test_the_gate_is_unchanged_when_loop_area_is_not_required():
    """`require_loop_area` is opt-in and stays that way — a sliver must not
    start failing callers that never asked for the area dimension."""
    cmp = compare_grades(_grade(7.2313, 27.1849), _grade(8.1937, 24.0068, ind=10.0))
    assert cmp.loop_compact is False
    assert cmp.beats_baseline is True, cmp.to_dict()


def test_perimeter_is_reported_even_when_absent():
    """Synthetic grades with no perimeter must not crash or silently claim
    compactness off a zero."""
    cmp = compare_grades(_grade(5.0, 0.0), _grade(8.0, 0.0, ind=10.0),
                         require_loop_area=True)
    assert cmp.hot_loop_perimeter_mm == (0.0, 0.0)
    assert cmp.loop_perimeter_improved is False
    assert cmp.loop_compact is True          # no perimeter evidence => area decides
