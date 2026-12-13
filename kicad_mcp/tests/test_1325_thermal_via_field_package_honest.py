"""SR-1325 — the thermal via field and the ``thermal`` consideration were
PACKAGE-BLIND.

Both keyed off the bounding box of *every* pad on the IC. Nothing on either side
asked whether the package actually has an exposed (thermal) pad, so on a 5-pin
SOT-23 — the TLV757P DBV variant, whose datasheet Table 4-1 prints ``—`` in the
thermal-pad row — the generator laid a 3x3 via grid over the lead span and the
grader reported

    r5 thermal  tier=copper  applicable=True  satisfied=True  m=5 vias
                detail: "5 GND vias under the U1 thermal pad"

a perfect 1.0 on a thermal pad the package does not have. The rule's own declared
``pad`` field was never read.

MEASURED before the fix, gridding the lead bbox:

    lmr33630  SOIC-8-EP, EP 3.00 x 3.00 mm    24 vias:  8 on the EP,
                                              13 on bare laminate, 3 through
                                              FOREIGN pads (that half is SR-1324)
    adp5052   LFCSP,     EP 5.15 x 5.15 mm    54 vias: 49 on the EP,  5 bare
    bq25622   WQFN-HR-18, NO exposed pad       2 vias:  0 inside ANY pad

The bq25622 row is the whole argument in one line: a "thermal" via field whose
every via lands on bare laminate is not a thermal path. Vias between the leads of
a package with no bottom-side metal cost drill count and routing space and
conduct nothing.

Both sides now go through :mod:`kicad_mcp.analysis.thermal_geometry`, whose own
docstring already required that the footprint reader and ``analyze_thermal``
share one rule — "or a board result and a pre-layout estimate would disagree
about the same part". A generator and its grader disagreeing is the same defect.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.analysis.thermal_geometry import (
    classify_thermal_source,
    exposed_pad_extent,
    exposed_pad_of,
)

DATASETS = Path(__file__).parent / "datasets"


def _pad(num, x, y, w, h, net="GND"):
    return (num, SimpleNamespace(world_at=(x, y), size_mm=(w, h), net=net))


def _pads(ref, entries):
    return {(ref, num): p for num, p in entries}


# --- the shared rule --------------------------------------------------------

def test_a_lead_frame_package_has_no_exposed_pad():
    """Five equal leads: nothing is categorically larger, so there is no thermal
    pad and both helpers say so. This is the TLV757P DBV shape."""
    pads = _pads("U1", [_pad(str(i), i * 1.0, 0.0, 0.5, 0.5) for i in range(1, 6)])
    assert exposed_pad_of(pads, "U1") is None
    assert exposed_pad_extent(pads, "U1") is None


def test_an_exposed_pad_is_found_and_its_extent_is_the_pad_not_the_bbox():
    """The EP's extent must be the PAD, not the span of the leads around it —
    that difference is the whole defect."""
    entries = [_pad(str(i), i * 2.0, 0.0, 0.4, 0.4) for i in range(1, 6)]
    entries.append(_pad("9", 5.0, 0.0, 3.0, 3.0))          # the thermal pad
    pads = _pads("U1", entries)
    ep = exposed_pad_of(pads, "U1")
    assert ep is not None and ep.size_mm == (3.0, 3.0)
    x0, y0, x1, y1 = exposed_pad_extent(pads, "U1")
    assert (x0, y0, x1, y1) == (3.5, -1.5, 6.5, 1.5)
    # the lead bbox is much wider — what the old code gridded
    assert x0 > 2.0 - 0.2 and x1 < 10.0 + 0.2


def test_a_split_thermal_pad_yields_the_whole_land():
    """KiCad routinely splits one logical pad into several rectangles (the
    module docstring calls this out, and RWL0009A declares pad "2" twice). The
    extent must span every rectangle of the winning NUMBER, or a grid anchored
    on it would cover a fraction of the die-attach land.

    Modelled with a ``_parse_pad_apertures``-shaped mapping — every aperture of
    each number. Until SR-3508 this test stored ONE 2 x 2 mm rectangle under pad
    "9" and asserted that rectangle back, so it never held a split pad at all;
    more cases in ``test_exposed_pad_apertures_3508.py``."""
    pads = {("U1", str(i)): [SimpleNamespace(world_at=(i * 2.0, 0.0),
                                             size_mm=(0.4, 0.4), net="VIN")]
            for i in range(1, 5)}
    # pad "9", two 2 x 2 mm rectangles 0.2 mm apart -> a 4.2 x 2 mm land
    pads[("U1", "9")] = [
        SimpleNamespace(world_at=(4.0, 0.0), size_mm=(2.0, 2.0), net="GND"),
        SimpleNamespace(world_at=(6.2, 0.0), size_mm=(2.0, 2.0), net="GND")]
    assert exposed_pad_extent(pads, "U1") == pytest.approx((3.0, -1.0, 7.2, 1.0))


def test_no_pads_at_all_is_not_an_exposed_pad():
    assert exposed_pad_of({}, "U1") is None
    assert exposed_pad_extent({("U2", "1"): SimpleNamespace(
        world_at=(0, 0), size_mm=(1, 1), net=None)}, "U1") is None


@pytest.mark.parametrize("mod", sorted(DATASETS.rglob("*.kicad_mod")))
def test_the_board_side_helper_agrees_with_the_footprint_rule(mod):
    """The contract that makes this fix safe: for every footprint in the tree,
    ``exposed_pad_of`` (board pads) and ``classify_thermal_source`` (the
    footprint reader) reach the SAME verdict. If these ever diverge, a generator
    and a grader can disagree about whether the part has a thermal pad — which is
    exactly the class of bug SR-1325 reports."""
    from kicad_mcp.footprints.parse import parse_kicad_mod
    try:
        fp = parse_kicad_mod(mod)
    except Exception:
        pytest.skip(f"{mod.name} does not parse")
    areas: dict = {}
    entries = []
    for p in getattr(fp, "pads", []):
        try:
            w, h = p.size_mm
            x, y = p.at_mm if hasattr(p, "at_mm") else (0.0, 0.0)
        except Exception:
            pytest.skip("pad geometry unavailable")
        num = str(p.number)
        areas[num] = areas.get(num, 0.0) + w * h
        entries.append((num, SimpleNamespace(world_at=(x, y), size_mm=(w, h),
                                             net="GND")))
    if not areas or not any(areas.values()):
        pytest.skip("no pad areas")
    verdict = classify_thermal_source(areas)
    # every aperture under its own number (SR-3508) — this used to key a repeated
    # number "<num>#<i>", i.e. as a different pad, which is not the summed rule
    pads: dict = {}
    for num, p in entries:
        pads.setdefault(("U1", num), []).append(p)
    ep = exposed_pad_of(pads, "U1")
    assert (ep is not None) == (verdict["source"] == "exposed_pad"), (
        mod.name, verdict)


# --- the grader -------------------------------------------------------------
#
# `_grade_thermal` is called with already-parsed pads/vias, so the branch is
# exercised directly rather than through a two-minute board build. The end-to-end
# path is covered by the generator tests below and by test_layout_considerations.

def _grade(pads, vias, ic="U1", floor=4):
    """Run `_grade_thermal` and return the single ConsiderationCheck it appends."""
    from kicad_mcp.authoring.recipes.considerations_grader import _grade_thermal

    score = SimpleNamespace(checks=[])
    lc = SimpleNamespace(rule=5, type="thermal", cite="p1", derived="", weight=None,
                         pad="EP")
    circuit = SimpleNamespace(nets=[SimpleNamespace(
        name="GND", nodes=[(ic, "9"), ("C1", "2")])])
    bound = SimpleNamespace(ic_ref=ic)
    th = SimpleNamespace(thermal_via_floor=floor)

    def _w(_lc):
        return 1.0

    def _na(lc_, tier, detail, nets=()):
        score.checks.append(SimpleNamespace(
            rule=lc_.rule, type=lc_.type, tier=tier, nets=list(nets),
            applicable=False, measured=None, satisfied=False, detail=detail))

    _grade_thermal(score, lc, bound, circuit, pads, vias, True, th, _w, _na)
    assert len(score.checks) == 1, score.checks
    return score.checks[0]


def _lead_frame_pads(ic="U1"):
    """A SOT-23-5 shape: five equal leads in two rows (3 bottom, 2 top), no
    thermal pad. Two rows because that is the real package — and because a
    single row gives a zero-height window, which is a fixture artifact rather
    than anything the code decides."""
    pads = {(ic, str(i)): SimpleNamespace(world_at=((i - 1) * 0.95, 0.0),
                                          size_mm=(0.6, 1.1), net="GND")
            for i in range(1, 4)}
    pads[(ic, "4")] = SimpleNamespace(world_at=(1.90, 2.6), size_mm=(0.6, 1.1),
                                      net="GND")
    pads[(ic, "5")] = SimpleNamespace(world_at=(0.0, 2.6), size_mm=(0.6, 1.1),
                                      net="GND")
    return pads


def _ep_pads(ic="U1"):
    """A SOIC-8-EP shape: eight leads around a 3 x 3 mm thermal pad at (5, 0)."""
    pads = {(ic, str(i)): SimpleNamespace(world_at=(i * 1.27, 3.0),
                                          size_mm=(0.6, 1.1), net="VIN")
            for i in range(1, 9)}
    pads[(ic, "9")] = SimpleNamespace(world_at=(5.0, 0.0), size_mm=(3.0, 3.0),
                                      net="GND")
    return pads


def test_a_lead_frame_package_scores_NA_not_satisfied():
    """The headline. Five GND vias under the body of a package with no thermal
    pad used to read `applicable=True satisfied=True 5 vias` and score 1.0."""
    vias = {"GND": [(1.0, 0.0), (2.0, 0.0), (3.0, 0.0), (4.0, 0.0), (4.5, 0.0)]}
    chk = _grade(_lead_frame_pads(), vias)
    assert chk.applicable is False, chk
    assert chk.satisfied is False
    assert "no exposed thermal pad" in chk.detail


def test_an_exposed_pad_package_still_counts_and_still_passes():
    """The null control for the test above: with a real thermal pad the check is
    applicable and satisfied exactly as before, so the N/A is a package verdict
    and not the grader having stopped working."""
    vias = {"GND": [(4.5, -0.5), (4.5, 0.5), (5.5, -0.5), (5.5, 0.5)]}
    chk = _grade(_ep_pads(), vias, floor=4)
    assert chk.applicable is True and chk.satisfied is True
    assert chk.measured == 4
    assert "exposed pad" in chk.detail


def test_vias_between_the_leads_no_longer_count_toward_the_thermal_rule():
    """⚠ The anti-vacuity test, and the one that actually pins the fix.

    These four vias sit inside the IC's overall PAD-EXTENT BBOX — which is what
    the grader used to measure — but outside the 3 x 3 mm thermal pad. Under the
    old code they counted and the rule scored satisfied; they conduct nothing,
    because there is no bottom-side metal above them.

    If this test ever passes with `measured == 4`, the grader has gone back to
    measuring the bbox."""
    pads = _ep_pads()
    # up by the lead row at y=3.0, far from the EP centred on (5, 0)
    vias = {"GND": [(2.0, 2.6), (3.0, 2.6), (8.0, 2.6), (9.0, 2.6)]}
    # ... and they ARE inside the old bbox, or this test proves nothing
    xs = [p.world_at[0] for p in pads.values()]
    ys = [p.world_at[1] for p in pads.values()]
    for vx, vy in vias["GND"]:
        assert min(xs) <= vx <= max(xs) and min(ys) <= vy <= max(ys), (
            "fixture broken: the via must lie inside the old lead bbox")
    chk = _grade(pads, vias, floor=4)
    assert chk.applicable is True
    assert chk.measured == 0, chk
    assert chk.satisfied is False


def test_no_drilled_vias_is_still_NA_before_the_package_question():
    """Placement-only golds keep their existing verdict — the EP check must not
    reorder ahead of the "no vias" one and start failing hand boards for fab
    copper they were never meant to carry."""
    chk = _grade(_ep_pads(), {})
    assert chk.applicable is False
    assert "no drilled vias" in chk.detail


# --- the generator ----------------------------------------------------------

def test_the_field_is_gridded_on_the_exposed_pad_not_the_lead_bbox():
    """The generator's grid window. With an EP the window IS the pad; without
    one it falls back to the pad-extent bbox.

    Checked through the window helper rather than a two-minute board build,
    because the DRC-filtered end state is measured in the corpus numbers quoted
    in the module docstring (lmr33630 24 -> 12, all 12 on the pad)."""
    ep = _ep_pads()
    x0, y0, x1, y1 = exposed_pad_extent(ep, "U1")
    assert (x0, y0, x1, y1) == (3.5, -1.5, 6.5, 1.5)
    # the lead bbox — what the grid used to span — is wider AND is centred on the
    # lead row, i.e. mostly over plastic
    xs = [p.world_at[0] for p in ep.values()]
    ys = [p.world_at[1] for p in ep.values()]
    assert (max(xs) - min(xs)) > (x1 - x0)
    assert max(ys) > y1


def test_a_lead_frame_package_keeps_its_plane_stitch():
    """⚠ SR-1325 asks for NOTHING to be stamped on a package with no exposed pad.
    That half is deliberately NOT shipped, and this pins why so nobody
    "finishes" it without re-measuring.

    On bq25622 (WQFN-HR-18, no EP) every field via lands on bare laminate — the
    issue is right that it is not a thermal path. But those vias are the board's
    only under-IC PGND plane stitch, and the ground-truth rubric MEASURES them:
    with the field removed, `under_ic_via_field` reports
    `dc_return_resistance_mohm: inf` and the E2 gate FAILS
    (`test_ground_truth_runner.py::test_via_stitch_ground_truth_is_green`).
    Deleting a stitch a gate measures, to fix a label, is the wrong trade.

    The mislabelling is fixed where it is actually read — `_grade_thermal`
    reports N/A instead of 1.0. To finish the generator half, give the stitch its
    own name and its own gate, then change this test."""
    from kicad_mcp.authoring.recipes.hot_loop import via_field_window

    pads = _lead_frame_pads()
    assert exposed_pad_extent(pads, "U1") is None
    win = via_field_window(pads, "U1")
    assert win is not None, "the lead-frame stitch must survive"
    xs = [p.world_at[0] for p in pads.values()]
    ys = [p.world_at[1] for p in pads.values()]
    assert win == (min(xs), min(ys), max(xs), max(ys))


def test_the_window_is_the_exposed_pad_when_there_is_one():
    """The shipped half, behaviourally: with an EP the grid window IS the pad,
    strictly inside the lead bbox it used to span."""
    from kicad_mcp.authoring.recipes.hot_loop import via_field_window

    pads = _ep_pads()
    win = via_field_window(pads, "U1")
    assert win == (3.5, -1.5, 6.5, 1.5)
    xs = [p.world_at[0] for p in pads.values()]
    ys = [p.world_at[1] for p in pads.values()]
    bbox = (min(xs), min(ys), max(xs), max(ys))
    assert win != bbox
    assert win[0] > bbox[0] and win[3] < bbox[3]


def test_the_window_honours_inset_and_refuses_a_collapsed_one():
    from kicad_mcp.authoring.recipes.hot_loop import via_field_window

    pads = _ep_pads()
    assert via_field_window(pads, "U1", inset_mm=0.5) == (4.0, -1.0, 6.0, 1.0)
    # inset wider than the pad collapses the window -> no field, not a crash
    assert via_field_window(pads, "U1", inset_mm=2.0) is None
    assert via_field_window(pads, "U9") is None
