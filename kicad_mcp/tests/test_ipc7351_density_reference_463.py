"""#463: the IPC-7351 calculator at density A, B and C against sources that are
not KiCad.

``data/ipc7351_density_reference_463.json`` holds the numbers, where each came
from (repository, commit, licence) and how independent it is. The main source is
a set of footprints extracted from PCB Libraries' IPC-7351 viewer, which has all
three levels. Its files are from June 2008. IPC-7351B came out in June 2010, so the
lands follow the original standard or revision A. Agreement says the goals and the
arithmetic here are right; it is not a check against another standard.

What was measured, on 22 packages at three levels, with the calculator unrounded
and at the viewer's placement tolerance (0.10 mm; found from the viewer's own
land widths):

* outer span Z: within 0.068 mm in all 66 package-levels;
* inner span G: within 0.068 mm in the 37 package-levels that can be compared;
* land width X: within 0.026 mm, 21 packages, after the viewer's rule that a land
  is never wider than the pitch less 0.20 mm.

The viewer rounds centre spacing to 0.1 mm and length and width to 0.05 mm, so
0.075 mm on Z and G and 0.025 mm on X is what rounding alone can give. The one
0.026 mm (QFP80P1720 at C) is 0.001 mm over that.

G cannot be compared where the viewer pulls the heel back near the body (low
gull-wing packages, mostly at A and B), nor for J leads, whose inner span the
viewer took from a value we do not have. Level steps cover the J leads.

Not covered: SOT has no lands at A or C in any source of known origin. It uses the
gull-wing goals tested here. Pull-back no-lead has level steps only.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from silkrein.parts.footprints.ipc7351 import FILLET_GOALS, calculate_land_pattern

from ._stock_extraction import STOCK

REF = json.loads((Path(__file__).parent / "data" / "ipc7351_density_reference_463.json")
                 .read_text(encoding="utf-8"))
ROWS = {r["name"]: r for r in REF["viewer_rows"]}
STEPS = {f["goal_class"]: f for f in REF["viewer_level_steps"]["families"]}
KICAD_J_LEAD = REF["kicad_j_lead"]
LIBREPCB = {r["name"]: r for r in REF["librepcb_rows"]}

VIEWER_PLACE_TOL = 0.10
MIN_GAP = 0.20

#: The largest differences measured, plus 1 um for float noise.
Z_TOL, G_TOL, X_TOL = 0.069, 0.069, 0.027


def _calc(row: dict, density: str, **kw):
    keys = ("lead_span", "terminal_length", "terminal_width", "inner_span", "pitch_mm")
    return calculate_land_pattern(row["lead_form"], density=density,
                                  **{k: row[k] for k in keys if k in row}, **kw)


def _raw(row: dict, density: str):
    return _calc(row, density, round_lands=False, place_tol_mm=VIEWER_PLACE_TOL)


def _capped(row: dict, x: float) -> float:
    return min(x, row["pitch_mm"] - MIN_GAP) if "pitch_mm" in row else x


def _cases(what: str) -> list[tuple[str, str]]:
    if what == "heel":
        return [(n, d) for n, r in ROWS.items() for d in r["heel_compared"]]
    if what == "width":
        return [(n, d) for n, r in ROWS.items() if r["x_compared"] for d in "ABC"]
    return [(n, d) for n in ROWS for d in "ABC"]


def test_reference_table_covers_every_level():
    """The counts the module docstring states. A row dropped from the table, or a
    level marked not comparable, shows up here."""
    assert len(ROWS) == 22
    assert {r["lead_form"] for r in ROWS.values()} == {
        "gull_wing", "no_lead", "chip", "j_lead"}
    assert len(_cases("outer")) == 66
    assert len(_cases("width")) == 63
    heel = _cases("heel")
    assert len(heel) == 37
    # Gull-wing heels are comparable at all three levels, not only at C.
    gull = [d for n, d in heel if ROWS[n]["lead_form"] == "gull_wing"]
    assert {d: gull.count(d) for d in "ABC"} == {"A": 2, "B": 3, "C": 8}


@pytest.mark.parametrize("name,density", _cases("outer"))
def test_outer_span_matches_the_viewer(name, density):
    row = ROWS[name]
    assert _raw(row, density).z_max_mm == pytest.approx(
        row["viewer_zgx"][density][0], abs=Z_TOL)


@pytest.mark.parametrize("name,density", _cases("heel"))
def test_inner_span_matches_the_viewer(name, density):
    row = ROWS[name]
    assert _raw(row, density).g_min_mm == pytest.approx(
        row["viewer_zgx"][density][1], abs=G_TOL)


@pytest.mark.parametrize("name,density", _cases("width"))
def test_land_width_matches_the_viewer(name, density):
    row = ROWS[name]
    assert _capped(row, _raw(row, density).x_max_mm) == pytest.approx(
        row["viewer_zgx"][density][2], abs=X_TOL)


def test_viewer_heel_is_only_ever_shorter_on_low_gull_wing():
    """Where a gull-wing heel is not comparable the viewer's land is the shorter
    one: it pulls the heel back near the body. The calculator does not, so there
    its lands reach further in, by up to 0.54 mm a side (SOIC-8 at A)."""
    extra = {(n, d): (ROWS[n]["viewer_zgx"][d][1] - _raw(ROWS[n], d).g_min_mm) / 2
             for n, r in ROWS.items() if r["lead_form"] == "gull_wing"
             for d in "ABC" if d not in r["heel_compared"]}
    assert len(extra) == 20
    assert min(extra.values()) > 0.05
    worst = max(extra, key=extra.get)
    assert worst == ("SOIC127P600X175-8", "A")
    assert extra[worst] == pytest.approx(0.538, abs=0.001)


def test_default_rounded_lands_against_the_viewer():
    """What a user gets: KiCad's 0.05 mm placement tolerance and rounding. The
    outer span is never larger than the viewer's and at most 0.10 mm shorter
    (0.05 mm a side); the width is within 0.05 mm."""
    dz = [ROWS[n]["viewer_zgx"][d][0] - _calc(ROWS[n], d).z_max_mm
          for n, d in _cases("outer")]
    assert min(dz) == pytest.approx(0.0, abs=1e-6)
    assert max(dz) == pytest.approx(0.10, abs=1e-6)
    dx = [ROWS[n]["viewer_zgx"][d][2] - _capped(ROWS[n], _calc(ROWS[n], d).x_max_mm)
          for n, d in _cases("width")]
    assert min(dx) >= -1e-6
    assert max(dx) == pytest.approx(0.05, abs=1e-6)


@pytest.mark.parametrize("cls", sorted(STEPS))
@pytest.mark.parametrize("levels,key", [("AB", "a_minus_b"), ("BC", "b_minus_c")])
def test_level_steps_match_the_viewer(cls, levels, key):
    """A step between two levels is twice the change of the goal, whatever the
    package. Mean over the family, so rounding averages out."""
    hi, lo = (FILLET_GOALS[cls].at(d) for d in levels)
    outer, inner = ("heel", "toe") if cls == "j_lead" else ("toe", "heel")
    dz, dg, dx = STEPS[cls][key]
    # Pull-back parts are few and their heels meet the thermal pad.
    tol = 0.07 if cls == "no_lead_pull_back" else 0.011
    assert dz == pytest.approx(2 * (getattr(hi, outer) - getattr(lo, outer)), abs=tol)
    assert dg == pytest.approx(-2 * (getattr(hi, inner) - getattr(lo, inner)), abs=tol)
    # Widths move by 0.04 mm or less on a 0.05 mm grid, or stop at the pitch rule.
    assert 0 <= dx <= 0.101


def test_j_lead_heel_is_the_outer_edge():
    """A J lead curls under the body, so the 0.55 / 0.35 / 0.15 heel goal belongs
    outside. It was on the inside, which left the PLCC-20 lands 0.9 / 0.7 / 0.5 mm
    short overall."""
    row = ROWS["PLCC127P990X990X457-20"]
    for density, goal in (("A", 0.55), ("B", 0.35), ("C", 0.15)):
        lp = _raw(row, density)
        assert lp.achieved["heel"] == pytest.approx(goal, abs=1e-3)
        assert lp.z_max_mm == pytest.approx(row["viewer_zgx"][density][0], abs=Z_TOL)
        assert lp.fillet_range["heel"] == pytest.approx(
            [(lp.z_max_mm - s) / 2 for s in reversed(row["lead_span"])], abs=1e-4)


def test_kicad_stock_plcc_is_a_known_disagreement():
    """KiCad's PLCC generator puts the toe goal outside and the heel goal inside. So
    the stock land is 0.70 mm shorter on both spans at B. The viewer's outer span
    sides with the calculator; its inner span is 1.35 mm shorter than ours."""
    assert KICAD_J_LEAD["package"] == "PLCC127P990X990X457-20"
    row = ROWS[KICAD_J_LEAD["package"]]
    lp = _calc(row, "B")
    z, g, x = KICAD_J_LEAD["stock_zgx"]
    assert lp.z_max_mm - z == pytest.approx(0.70)
    assert lp.g_min_mm - g == pytest.approx(0.70)
    assert lp.x_max_mm == pytest.approx(x)
    vz, vg, _ = row["viewer_zgx"]["B"]
    assert abs(lp.z_max_mm - vz) == pytest.approx(0.05)
    assert abs(z - vz) == pytest.approx(0.75)
    assert lp.g_min_mm - vg == pytest.approx(1.35)
    # The stock numbers are the same formula with the two goals exchanged.
    goals = FILLET_GOALS["j_lead"].at("B")
    swap = 2 * (goals.heel - goals.toe)
    assert (lp.z_max_mm - swap, lp.g_min_mm - swap) == pytest.approx((z, g))


def test_stock_plcc_table_matches_installed_library():
    path = STOCK / KICAD_J_LEAD["file"]
    if not path.is_file():
        pytest.skip("KiCad's stock footprint library is not installed")
    m = re.search(r'\(pad "4" smd \w+\s*\(at (-?[\d.]+) (-?[\d.]+)\)\s*'
                  r'\(size ([\d.]+) ([\d.]+)\)', path.read_text())
    assert m, "no left-side pad 4 found"
    centre, _, length, width = map(float, m.groups())
    assert [2 * abs(centre) + length, 2 * abs(centre) - length, width] == pytest.approx(
        KICAD_J_LEAD["stock_zgx"])


def test_inner_spans_that_are_not_compared_are_far_off():
    """The size of the gaps left out of the inner-span check, as LIMITATIONS.md
    states them."""
    gap = {(n, d): _raw(r, d).g_min_mm - r["viewer_zgx"][d][1]
           for n, r in ROWS.items() for d in "ABC" if d not in r["heel_compared"]}
    assert len(gap) == 29
    assert gap["SOIC127P600X175-8", "A"] == pytest.approx(-1.075, abs=0.001)
    for d in "ABC":
        assert gap["PLCC127P990X990X457-20", d] == pytest.approx(1.360, abs=0.001)
        assert gap["SOJ127P866X356-28", d] == pytest.approx(1.540, abs=0.001)
    assert max(map(abs, gap.values())) == pytest.approx(1.540, abs=0.001)


def test_width_of_a_fine_pitch_qfp_without_the_viewers_cap():
    row = ROWS["QFP40P1600X1600X160-128"]
    x = _raw(row, "A").x_max_mm
    assert x == pytest.approx(0.323, abs=0.001)
    assert _capped(row, x) == pytest.approx(row["viewer_zgx"]["A"][2])


# --- LibrePCB: a second generator --------------------------------------------


def _nominal(row: dict, density: str):
    """The calculator with every tolerance at zero, which is LibrePCB's method."""
    return _calc(row, density, round_lands=False, fab_tol_mm=0, place_tol_mm=0)


@pytest.mark.parametrize("name", ["RESC1608", "RESC2012", "RESC3216"])
@pytest.mark.parametrize("density", ["A", "B"])
def test_librepcb_chips_are_the_same_goals_without_tolerances(name, density):
    """Exact for every chip of 0603 and larger. LibrePCB has no level C chips."""
    row = LIBREPCB[name]
    assert set(row["zgx"]) == {"A", "B"}
    lp = _nominal(row, density)
    assert [lp.z_max_mm, lp.g_min_mm, lp.x_max_mm] == pytest.approx(row["zgx"][density])


def test_librepcb_0402_uses_a_smaller_toe():
    """The two sources disagree below 0603. LibrePCB's toe is 0.10 mm less than
    ours at A and at B. The viewer's 0402 (CAPC1005X55) and the printed 7351B
    table side with ours."""
    row = LIBREPCB["RESC1005"]
    for density in "AB":
        z, g, x = row["zgx"][density]
        lp = _nominal(row, density)
        assert (lp.z_max_mm - z) / 2 == pytest.approx(0.10)
        assert [lp.g_min_mm, lp.x_max_mm] == pytest.approx([g, x])


@pytest.mark.parametrize("name,viewer", [
    ("SOIC127P600X175-8", "SOIC127P600X175-8"),
    ("LQFP50P900X900X140-48", "QFP50P900X900X160-48")])
def test_librepcb_so_and_qfp_follow_another_method(name, viewer):
    """Not a check of this calculator: the same package's outer span moves 0.10 mm
    a level in LibrePCB and 0.35 to 0.40 mm in the 2008 viewer (IPC-7351 / 7351A)."""
    ours, theirs = LIBREPCB[name]["zgx"], ROWS[viewer]["viewer_zgx"]
    for hi, lo in ("AB", "BC"):
        assert ours[hi][0] - ours[lo][0] == pytest.approx(0.10, abs=0.005)
        assert 0.349 < theirs[hi][0] - theirs[lo][0] < 0.401
