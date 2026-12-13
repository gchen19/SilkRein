"""Issue SR-1106 — the antenna keep-out **generator** (authoring/antenna_keepout).

``analysis/antenna_rules`` shipped the checker for a PCB antenna's ground
clearance; nothing on the surface could author one. These tests are the dual
of ``tests/test_antenna_rules.py`` and share its fixture boards on purpose:
what the checker calls a defect there is what the generator has to remove
here, on the same geometry, so the two cannot drift apart into agreeing about
different boards.

The gate throughout is ``rules_after``, never "a zone was written". Two of the
tests are deliberately controls — ``replace_existing=False`` and a
single-layer area — because a generator that emits a zone and reports success
regardless is exactly the failure this whole lane exists to prevent.

DRC is off in every test (``drc=False``): it shells out to ``kicad-cli`` and
grades nothing these tests are about. The rule re-run is pure geometry and is
the verdict.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis.antenna_rules import antenna_keepout_report
from kicad_mcp.authoring.antenna_keepout import generate_antenna_keepout

from .test_antenna_rules import (
    _ANT_X0,
    _ANT_X1,
    _ANT_Y0,
    _ANT_Y1,
    _HINT,
    ASSET_TAG,
    _board,
)

# The area the asset-tag experiment script hand-wrote, and that
# design/pcb_antenna_verification_2026-07-28.md measured as 5.05 mm of
# overreach in -y. Scaled onto the synthetic board: over-clears every edge.
_STALE = (0.0, 0.0, 25.0, 20.0)

C1 = "antenna_keepout_declared"
C2 = "antenna_keepout_matches_footprint"


def _statuses(report):
    return {k: v["status"] for k, v in report["rules"].items()}


def _gen(pcb, **kw):
    kw.setdefault("drc", False)
    kw.setdefault("refill", False)
    return generate_antenna_keepout(pcb, antenna_ref="AE1", **kw)


# --- the gate ---------------------------------------------------------------

def test_a_board_with_no_keepout_gets_one_and_both_rules_flip(tmp_path):
    pcb = _board(tmp_path)
    out = _gen(pcb)
    assert out["ok"], out
    assert _statuses(out["rules_before"])[C1] == "fail"
    assert _statuses(out["rules_before"])[C2] == "fail"
    after = _statuses(out["rules_after"])
    assert after[C1] == "pass", out["rules_after"]["rules"][C1]
    assert after[C2] == "pass", out["rules_after"]["rules"][C2]


def test_the_rectangle_is_the_union_of_the_vendor_hint_and_the_radiator(
        tmp_path):
    """C2 grades the hint; C1 samples the radiator (pads included). Sizing to
    the hint alone leaves C1 failing, which is why the default is the union."""
    pcb = _board(tmp_path)
    out = _gen(pcb)
    hx0, hy0, hx1, hy1 = _HINT
    assert out["rect_source"] == "footprint_hint_union_radiator"
    assert out["rect_mm"][0] == pytest.approx(min(hx0, _ANT_X0))
    assert out["rect_mm"][1] == pytest.approx(min(hy0, _ANT_Y0))
    assert out["rect_mm"][2] == pytest.approx(max(hx1, _ANT_X1))
    assert out["rect_mm"][3] == pytest.approx(max(hy1, _ANT_Y1))
    assert out["geometry"]["recommended_keepout_bbox"] == list(_HINT)


def test_the_input_board_is_never_modified(tmp_path):
    pcb = _board(tmp_path)
    before = pcb.read_bytes()
    out = _gen(pcb)
    assert pcb.read_bytes() == before
    assert out["pcb_out"] != str(pcb)
    assert out["pcb_out"].endswith(".keepout.kicad_pcb")


def test_the_area_lands_on_every_copper_layer(tmp_path):
    pcb = _board(tmp_path)
    out = _gen(pcb)
    assert out["layers"] == ["F.Cu", "B.Cu"]
    text = Path(out["pcb_out"]).read_text()
    assert '(name "ANTENNA_KEEPOUT")' in text
    assert "(copperpour not_allowed)" in text


# --- the stale-area case, which is what the real board is made of -----------

def test_a_stale_over_clearing_area_is_replaced_not_accumulated(tmp_path):
    """C2 merges the bbox of EVERY copperpour-barring area on the board, so a
    hand-drawn one left in place keeps the rule failing however right the new
    area is. This is the asset tag's actual defect."""
    pcb = _board(tmp_path, keepout=_STALE)
    out = _gen(pcb)
    assert _statuses(out["rules_before"])[C2] == "fail"
    assert [a["bbox"] for a in out["removed_areas"]] == [list(_STALE)]
    after = _statuses(out["rules_after"])
    assert after[C1] == "pass"
    assert after[C2] == "pass", out["rules_after"]["rules"][C2]


def test_control_leaving_the_stale_area_in_place_keeps_c2_failing(tmp_path):
    """The control for the test above: same board, replacement disabled. If
    this passed, the replacement would be doing nothing and the test above
    would be measuring the emit rather than the fix."""
    pcb = _board(tmp_path, keepout=_STALE)
    out = _gen(pcb, replace_existing=False)
    assert out["removed_areas"] == []
    after = out["rules_after"]["rules"]
    assert after[C1]["status"] == "pass"      # coverage is fine either way
    assert after[C2]["status"] == "fail"      # the merged bbox still overreaches
    assert max(after[C2]["overreach_mm"].values()) > 0.5


def test_a_pour_allowing_rule_area_is_never_touched(tmp_path):
    """A switcher keep-out keeps ``copperpour allowed`` by design (SR-496) — it
    bars victim routing without deleting the return plane. Removing one to
    tidy up the antenna's clearance would delete a different board's
    reference."""
    switcher = """
	(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") (uuid "k2")
		(hatch edge 0.5)
		(keepout (tracks not_allowed) (vias not_allowed) (pads allowed)
			(copperpour allowed) (footprints allowed))
		(name "SW_KEEPOUT")
		(polygon (pts (xy 0 0) (xy 20 0) (xy 20 20) (xy 0 20))))"""
    pcb = _board(tmp_path, extra_items=switcher)
    out = _gen(pcb)
    assert out["removed_areas"] == []
    assert '(name "SW_KEEPOUT")' in Path(out["pcb_out"]).read_text()


# --- honest refusals and honest warnings ------------------------------------

def test_an_unknown_reference_designator_refuses(tmp_path):
    pcb = _board(tmp_path)
    out = generate_antenna_keepout(pcb, antenna_ref="AE9", drc=False)
    assert out["ok"] is False
    assert "AE9" in out["reason"]


def test_a_footprint_with_no_hint_sizes_from_the_radiator_and_says_so(tmp_path):
    """A footprint that ships no ``Dwgs.User`` outline leaves C2 *skipped*,
    which is a gap in the footprint and not a pass. The generator must say
    which of the two it did."""
    pcb = _board(tmp_path, hint=None)
    out = _gen(pcb)
    assert out["rect_source"] == "radiator_bbox"
    # The radiator bbox includes the feed PAD, which overhangs the fp_poly.
    assert out["rect_mm"] == [4.75, _ANT_Y0, _ANT_X1, 9.25]
    assert any("no Dwgs.User outline" in w for w in out["warnings"])
    assert _statuses(out["rules_after"])[C1] == "pass"
    assert _statuses(out["rules_after"])[C2] == "skipped"


def test_a_single_layer_area_warns_and_c1_still_fails(tmp_path):
    """A rule area on F.Cu alone leaves the pour on B.Cu directly under the
    radiator. The tool honours the request and refuses to call it a pass."""
    pcb = _board(tmp_path)
    out = _gen(pcb, layers=["F.Cu"])
    assert out["layers"] == ["F.Cu"]
    assert any("every copper layer" in w for w in out["warnings"])
    assert _statuses(out["rules_after"])[C1] == "fail"


def test_a_margin_that_over_clears_the_vendor_outline_warns(tmp_path):
    """More clearance is not safer: the plane edge is the counterpoise."""
    pcb = _board(tmp_path)
    out = _gen(pcb, margin_mm=2.0)
    assert any("over-clears" in w for w in out["warnings"])
    assert _statuses(out["rules_after"])[C2] == "fail"


def test_an_explicit_rectangle_wins_and_is_reported_as_such(tmp_path):
    pcb = _board(tmp_path)
    out = _gen(pcb, rect_mm=(3.0, 3.0, 17.0, 11.0))
    assert out["rect_source"] == "explicit"
    assert out["rect_mm"] == [3.0, 3.0, 17.0, 11.0]


def test_a_bogus_keepout_flag_is_refused_not_written(tmp_path):
    pcb = _board(tmp_path)
    out = generate_antenna_keepout(pcb, antenna_ref="AE1", drc=False,
                                   copperpour="maybe")
    assert out["ok"] is False
    assert "copperpour" in out["reason"]
    assert not (tmp_path / "b.keepout.kicad_pcb").exists()


def test_an_unknown_copper_layer_is_refused(tmp_path):
    pcb = _board(tmp_path)
    out = generate_antenna_keepout(pcb, antenna_ref="AE1", drc=False,
                                   layers=["In1.Cu"])
    assert out["ok"] is False
    assert "In1.Cu" in out["reason"]


# --- the .kicad_dru half ----------------------------------------------------

def test_the_dru_rule_bars_the_area_and_excuses_the_feed(tmp_path):
    """The zone's own flags are autorouter / fill hints; the DRU rule is what
    ``kicad-cli pcb drc`` enforces. The antenna's feed has to enter its own
    clearance region — that is the point of the antenna, not an intrusion."""
    pcb = _board(tmp_path)
    out = _gen(pcb)
    dru = Path(out["dru_path"]).read_text()
    assert "A.insideArea('ANTENNA_KEEPOUT')" in dru
    assert "A.NetName != 'RF_ANT'" in dru
    assert "disallow" in dru
    assert out["allow_nets"] == ["RF_ANT"]


def test_write_dru_false_writes_no_sidecar(tmp_path):
    pcb = _board(tmp_path)
    out = _gen(pcb, write_dru=False)
    assert "dru_path" not in out
    assert not (tmp_path / "b.keepout.kicad_dru").exists()


def test_an_existing_dru_survives_and_the_stale_rule_is_dropped(tmp_path):
    pcb = _board(tmp_path, keepout=_STALE)
    pcb.with_suffix(".kicad_dru").write_text(
        "(version 1)\n"
        '(rule "xtalk_A_B"\n\t(condition "A.NetName == \'A\'")\n'
        "\t(constraint clearance (min 0.3mm)))\n"
        '(rule "ko_ANTENNA_KEEPOUT"\n'
        "\t(condition \"A.insideArea('ANTENNA_KEEPOUT')\")\n"
        "\t(constraint disallow track))\n")
    out = _gen(pcb)
    dru = Path(out["dru_path"]).read_text()
    assert "xtalk_A_B" in dru                       # foreign rules survive
    assert dru.count('(rule "ko_ANTENNA_KEEPOUT"') == 1   # not duplicated
    assert "disallow track via zone" in dru         # and it is the new one


# --- the real board ---------------------------------------------------------

@pytest.mark.skipif(not ASSET_TAG.exists(), reason="asset tag board absent")
def test_asset_tag_the_two_hand_measured_deviations_are_repaired(tmp_path):
    """The board this lane exists for. Its keep-out was measured by hand in
    ``design/pcb_antenna_verification_2026-07-28.md`` as 1.45 mm short in +x
    and 5.05 mm of overreach in -y, and the checker reproduces both. One call
    has to turn that into a pass without an author touching geometry."""
    import shutil
    work = tmp_path / "tag.kicad_pcb"
    shutil.copy(ASSET_TAG, work)
    for ext in (".kicad_dru", ".kicad_pro"):
        src = ASSET_TAG.with_suffix(ext)
        if src.exists():
            shutil.copy(src, work.with_suffix(ext))

    before = antenna_keepout_report(work, antenna_ref="E1")
    assert before["rules"][C1]["status"] == "fail"
    assert before["rules"][C2]["shortfall_mm"]["+x"] == pytest.approx(1.45)
    assert before["rules"][C2]["overreach_mm"]["+y"] == pytest.approx(5.05)

    out = generate_antenna_keepout(work, antenna_ref="E1", drc=False,
                                   refill=False)
    assert out["ok"], out
    # The union of TI's Dwgs.User outline and the radiator (whose bbox
    # includes the feed and shorting pads, 0.5 mm below that outline).
    assert out["rect_mm"] == [4.85, 2.75, 20.05, 8.45]
    assert [a["bbox"] for a in out["removed_areas"]] == [[0.0, 0.0, 18.6, 13.0]]

    after = out["rules_after"]["rules"]
    assert after[C1]["status"] == "pass", after[C1]
    assert after[C2]["status"] == "pass", after[C2]
    assert after[C2]["shortfall_mm"] == {"-x": 0.0, "-y": 0.0,
                                         "+x": 0.0, "+y": 0.0}
    # The only overreach left is the 0.5 mm the pads themselves need, which is
    # exactly the rule's own tolerance. Pinned because it is the tight spot:
    # a pad that sat further out would not fit under the default tolerance and
    # the tool would have to say so rather than quietly over-clear.
    assert after[C2]["overreach_mm"] == {"-x": 0.0, "-y": 0.0,
                                         "+x": 0.0, "+y": 0.5}
    # C3 was passing before and must not be broken by moving the area.
    assert after["antenna_keepout_clear"]["status"] == "pass"
