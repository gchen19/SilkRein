"""SR-1488 item 2 — the census scores each half against the nuisance spread.

The arithmetic is tested on synthetic metrics (fast, exact); one smoke test
proves the arms are real recipes that ``build_project`` accepts.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.recipes import halves_census as HC
from kicad_mcp.authoring.recipes.schema import LayoutRecipe


def _m(p, raw=None, area=None):
    return {"placement": p, "raw": p if raw is None else raw,
            "area": p if area is None else area, "provenance": "measured"}


def _row(bare, placement, copper=None, full=None, **kw):
    copper = copper or bare
    full = full or bare
    return HC.score_row({"bare": [_m(x) for x in bare],
                         "placement": [_m(x) for x in placement],
                         "copper": [_m(x) for x in copper],
                         "full": [_m(x) for x in full]}, **kw)


BARE = [10.0, 10.2, 9.9, 10.1]          # null band: ~3 %


def test_null_is_bare_against_next_member():
    nd = HC.null_deltas([_m(x) for x in BARE], "placement")
    assert len(nd) == len(BARE)
    # member 0 vs member 1: (10 - 10.2) / 10
    assert nd[0] == pytest.approx(-2.0)


def test_a_consistent_loss_beyond_the_band_is_a_loss_and_demotes():
    row = _row(BARE, [x * 1.3 for x in BARE])           # 30 % worse everywhere
    pv = row["comparisons"]["placement_vs_bare"]["placement"]
    assert pv["verdict"] == "loss"
    assert pv["median"] == pytest.approx(-30.0)
    assert row["demote_placement"] is True


def test_a_loss_inside_the_band_is_noise_and_does_not_demote():
    """The SR-1720 trap: a delta smaller than what nuisance alone moves."""
    row = _row(BARE, [x * 1.01 for x in BARE])          # 1 % worse < ~3 % band
    assert row["comparisons"]["placement_vs_bare"]["placement"]["verdict"] == "within_noise"
    assert row["demote_placement"] is False


def test_a_large_median_with_one_disagreeing_member_is_noise():
    pl = [13.0, 13.3, 12.9, 9.0]                        # member 3 wins
    row = _row(BARE, pl)
    assert row["comparisons"]["placement_vs_bare"]["placement"]["verdict"] == "within_noise"


def test_a_still_bare_arm_does_not_zero_the_band():
    """Measured on lt8640: the bare board is identical under every nuisance
    member while the recipe arm moves. A bare-only null would be 0 and certify
    any consistent delta; the band is the wider of the two arms'."""
    bare = [10.0] * 4
    pl = [9.9, 9.0, 9.95, 9.1]                          # moves ~10 % on its own
    row = _row(bare, pl)
    assert row["null"]["bare"]["placement"]["band"] == 0.0
    pv = row["comparisons"]["placement_vs_bare"]["placement"]
    assert pv["band"] > 9.0
    assert pv["verdict"] == "within_noise"


def test_a_consistent_win_is_a_win():
    row = _row(BARE, [x * 0.5 for x in BARE])
    assert row["comparisons"]["placement_vs_bare"]["placement"]["verdict"] == "win"
    assert row["demote_placement"] is False


def test_single_member_certifies_nothing():
    """k=1 is SR-1362's census: a delta with no null band is never a verdict."""
    row = _row([10.0], [20.0])
    assert row["null"]["bare"]["placement"]["band"] is None
    assert row["comparisons"]["placement_vs_bare"]["placement"]["verdict"] == "within_noise"
    assert row["demote_placement"] is False


def test_hot_loop_null_recipe_is_na_not_zero_margin():
    """SR-1362's footnote: the LDOs are N/A on the loop axes, and the row says so."""
    row = _row(BARE, BARE, loop_applies=False)
    assert row["loop_applies"] is False
    assert row["demote_placement"] is None
    for comp in row["comparisons"].values():
        assert all(v["verdict"] == "n/a" for v in comp.values())


def test_a_failed_build_drops_only_its_pairing():
    metrics = {a: [_m(x) for x in BARE] for a in HC.ARMS}
    metrics["placement"] = [_m(x * 1.3) for x in BARE]
    metrics["placement"][2] = None
    row = HC.score_row(metrics)
    assert len(row["comparisons"]["placement_vs_bare"]["placement"]["deltas"]) == 3
    assert row["demote_placement"] is True


def test_zero_reference_axis_is_na():
    metrics = {a: [_m(x, area=0.0) for x in BARE] for a in HC.ARMS}
    row = HC.score_row(metrics)
    assert row["comparisons"]["full_vs_bare"]["area"]["verdict"] == "n/a"


def test_every_comparison_is_reported():
    row = _row(BARE, BARE)
    assert set(row["comparisons"]) == {
        "placement_vs_bare", "copper_vs_bare", "full_vs_bare", "full_vs_copper",
        "full_vs_placement"}


def test_arm_recipe_splits_through_halves():
    from kicad_mcp.authoring.recipes import library_recipe
    rec = library_recipe("adp5052")
    assert HC.arm_recipe(rec, "bare") is None
    assert HC.arm_recipe(rec, "full") is rec
    pl, cu = HC.arm_recipe(rec, "placement"), HC.arm_recipe(rec, "copper")
    assert isinstance(pl, LayoutRecipe) and isinstance(cu, LayoutRecipe)
    assert rec.pours and not pl.pours and cu.pours == rec.pours
    assert rec.companions and not cu.companions and pl.companions == rec.companions
    # BOTH rides in both arms
    assert pl.hot_loop == cu.hot_loop == rec.hot_loop
    with pytest.raises(ValueError):
        HC.arm_recipe(rec, "neither")


def _census_script():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).parent.parent / "scripts" / "recipe_margin_census.py"
    spec = importlib.util.spec_from_file_location("_census_1488", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_committed_census_report_keeps_the_na_footnote_and_the_demotion_flag():
    """The committed 2026-11-26 census re-scores from its stored metrics. The
    hot_loop-null rows print as N/A (not zero-margin), and tps65263 is the one row
    that meets item 3's bar."""
    from pathlib import Path
    data = Path(__file__).parent.parent.parent / "design/recipe_halves_census_2026-11-26.json"
    out = _census_script().report(data)
    for ldo in ("ams1117", "lt3045", "tlv70033", "ltm4644"):
        assert f"{ldo:<26} n/a — hot_loop: null (not zero-margin)" in out
    demoted = [ln for ln in out.splitlines() if "demote_placement=True" in ln]
    assert len(demoted) == 1
    lines = out.splitlines()
    idx = lines.index(demoted[0])
    assert lines[idx - 1].startswith("tps65263")
