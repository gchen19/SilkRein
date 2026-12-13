"""Issue SR-583 slice C — antenna keepout rules (analysis/antenna_rules.py).

Two tiers:

* Synthetic boards built in-test, one defect at a time. They are written here
  rather than committed because each is ~30 lines of s-expression and the
  defect is the point — a reader can see exactly what makes the bad variant
  bad, which a committed binary-ish fixture hides.
* A regression against the **real** board the rules were written for,
  ``experiments/asset_tag_ble_2026-07-25`` (tracked). Its two keepout
  deviations were measured by hand in
  ``design/pcb_antenna_verification_2026-07-28.md`` before these rules existed:
  **1.45 mm short in +x** and **5.05 mm of overreach**. Reproducing both
  numbers is what says the rules measure the thing that was measured.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis.antenna_rules import (
    ANTENNA_CITATIONS,
    ANTENNA_RULES,
    antenna_keepout_report,
)

REPO = Path(__file__).resolve().parents[2]
ASSET_TAG = (REPO / "experiments" / "asset_tag_ble_2026-07-25" / "boards"
             / "tag_pcb_antenna" / "tag_pcb_antenna.kicad_pcb")

# The radiator: a 10 x 4 mm patch of graphic copper owned by AE1, plus its
# feed pad. Deliberately an fp_poly with NO net -- that is what a library
# antenna is, and why these rules key off a footprint reference (SR-651).
_ANT_X0, _ANT_Y0, _ANT_X1, _ANT_Y1 = 5.0, 5.0, 15.0, 9.0
# The footprint's own recommended keepout, on Dwgs.User: 1 mm around it.
_HINT = (4.0, 4.0, 16.0, 10.0)


def _rect(x0, y0, x1, y1):
    return f"(xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})"


def _board(tmp_path: Path, *, keepout=None, hint=_HINT, extra_items="",
           name="b.kicad_pcb") -> Path:
    ko = ""
    if keepout is not None:
        ko = f"""
	(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") (uuid "k1")
		(hatch edge 0.5)
		(keepout (tracks not_allowed) (vias not_allowed) (pads not_allowed)
			(copperpour not_allowed) (footprints allowed))
		(polygon (pts {_rect(*keepout)})))"""
    hint_lines = ""
    if hint is not None:
        hx0, hy0, hx1, hy1 = hint
        hint_lines = f"""
		(fp_poly (pts {_rect(hx0, hy0, hx1, hy1)})
			(stroke (width 0.15) (type solid)) (fill no)
			(layer "Dwgs.User") (uuid "h1"))"""
    text = f"""(kicad_pcb
	(version 20241229)
	(generator "test")
	(paper "A4")
	(layers
		(0 "F.Cu" signal)
		(31 "B.Cu" signal)
		(44 "Edge.Cuts" user)
		(46 "Dwgs.User" user)
	)
	(net 0 "")
	(net 1 "RF_ANT")
	(net 2 "GND")
	(footprint "RF_Antenna:Test_IFA"
		(layer "F.Cu")
		(at 0 0 0)
		(property "Reference" "AE1" (at 0 0 0) (layer "F.SilkS") (uuid "r1")
			(effects (font (size 1 1) (thickness 0.15))))
		(fp_poly (pts {_rect(_ANT_X0, _ANT_Y0, _ANT_X1, _ANT_Y1)})
			(stroke (width 0) (type solid)) (fill yes)
			(layer "F.Cu") (uuid "p1")){hint_lines}
		(pad "1" smd rect (at 5 9) (size 0.5 0.5) (layers "F.Cu")
			(net 1 "RF_ANT") (uuid "pad1"))
	)
	(zone (net 2) (net_name "GND") (layer "B.Cu") (uuid "z1")
		(hatch edge 0.5)
		(polygon (pts {_rect(0, 0, 40, 30)}))
		(filled_polygon (layer "B.Cu") (pts {_rect(0, 0, 40, 30)}))){ko}{extra_items}
)
"""
    out = tmp_path / name
    out.write_text(text)
    return out


def _rule(res, name):
    return res["rules"][name]


# --- C1: the keepout must exist and cover the radiator ----------------------

def test_no_keepout_at_all_fails_even_though_a_pour_outline_covers_it(tmp_path):
    """The board has a full-board GND pour and no rule area. That is the SR-662
    defect: the pour fills straight over and under the radiator.

    It is also why the check cannot be 'is the antenna inside a pour outline' —
    on a CORRECT board the outline still spans the antenna, because a rule area
    stops the copper without changing the outline. The rule area is the only
    record there is."""
    res = antenna_keepout_report(_board(tmp_path, keepout=None),
                                 antenna_ref="AE1")
    r = _rule(res, "antenna_keepout_declared")
    assert r["status"] == "fail"
    assert r["coverage"] == 0.0
    assert set(r["uncovered_by_layer"]) == {"F.Cu", "B.Cu"}
    assert any(f["rule"] == "antenna_keepout_declared" for f in res["findings"])


def test_keepout_covering_the_radiator_on_every_layer_passes(tmp_path):
    res = antenna_keepout_report(_board(tmp_path, keepout=_HINT),
                                 antenna_ref="AE1")
    r = _rule(res, "antenna_keepout_declared")
    assert r["status"] == "pass"
    assert r["coverage"] == 1.0
    assert r["uncovered_by_layer"] == {}
    # The radiator is graphics AND pads: the 0.5 mm feed pad at (5, 9) pushes
    # the extent out past the fp_poly on two sides. Taking either alone
    # under-states it, which on SWRA117D is the difference between clearing
    # the antenna and clipping its feed.
    assert r["radiator_bbox"] == [4.75, _ANT_Y0, _ANT_X1, 9.25]


def test_keepout_that_clips_the_radiator_is_caught(tmp_path):
    """A rule area 2 mm short in +x leaves the radiator's tip in the pour."""
    clipped = (_HINT[0], _HINT[1], _ANT_X1 - 2.0, _HINT[3])
    res = antenna_keepout_report(_board(tmp_path, keepout=clipped),
                                 antenna_ref="AE1")
    r = _rule(res, "antenna_keepout_declared")
    assert r["status"] == "fail"
    assert 0.0 < r["coverage"] < 1.0


def test_a_single_layer_keepout_is_not_enough(tmp_path):
    """Clearing F.Cu but leaving the B.Cu plane under the radiator is the
    commonest version of this mistake, and it is fatal — the plane directly
    beneath is what shorts out the antenna."""
    board = _board(tmp_path, keepout=None, extra_items=f"""
	(zone (net 0) (net_name "") (layer "F.Cu") (uuid "k2")
		(hatch edge 0.5)
		(keepout (copperpour not_allowed))
		(polygon (pts {_rect(*_HINT)})))""")
    r = _rule(antenna_keepout_report(board, antenna_ref="AE1"),
              "antenna_keepout_declared")
    assert r["status"] == "fail"
    assert r["uncovered_by_layer"].get("B.Cu"), r["uncovered_by_layer"]
    assert "F.Cu" not in r["uncovered_by_layer"]


# --- C2: match the footprint's own recommendation ---------------------------

def test_keepout_matching_the_footprint_hint_passes(tmp_path):
    r = _rule(antenna_keepout_report(_board(tmp_path, keepout=_HINT),
                                     antenna_ref="AE1"),
              "antenna_keepout_matches_footprint")
    assert r["status"] == "pass"
    assert r["recommended_bbox"] == list(_HINT)
    assert max(r["shortfall_mm"].values()) == 0.0
    assert max(r["overreach_mm"].values()) == 0.0


def test_shortfall_against_the_footprint_hint_names_the_edge(tmp_path):
    short = (_HINT[0], _HINT[1], _HINT[2] - 1.45, _HINT[3])
    r = _rule(antenna_keepout_report(_board(tmp_path, keepout=short),
                                     antenna_ref="AE1"),
              "antenna_keepout_matches_footprint")
    assert r["status"] == "fail"
    assert r["shortfall_mm"]["+x"] == pytest.approx(1.45)
    assert r["shortfall_mm"]["-x"] == 0.0
    assert r["uncovered_samples"] > 0


def test_over_clearing_fails_too_because_the_plane_is_the_counterpoise(tmp_path):
    """The counter-intuitive half. More clearance is not safer for an IFA: the
    ground plane is the counterpoise, so moving its edge away retunes the
    antenna just as surely as crowding it. A rule that only checked 'covers
    the recommendation' would pass this board."""
    big = (_HINT[0] - 5.0, _HINT[1], _HINT[2], _HINT[3])
    r = _rule(antenna_keepout_report(_board(tmp_path, keepout=big),
                                     antenna_ref="AE1"),
              "antenna_keepout_matches_footprint")
    assert r["status"] == "fail"
    assert r["uncovered_samples"] == 0, "it does cover the recommendation"
    assert r["overreach_mm"]["-x"] == pytest.approx(5.0)
    msg = [f for f in antenna_keepout_report(
        _board(tmp_path, keepout=big), antenna_ref="AE1")["findings"]
        if f.get("kind") == "overreach"]
    assert msg and "counterpoise" in msg[0]["message"]


def test_missing_footprint_hint_skips_and_says_it_is_not_a_pass(tmp_path):
    r = _rule(antenna_keepout_report(_board(tmp_path, keepout=_HINT, hint=None),
                                     antenna_ref="AE1"),
              "antenna_keepout_matches_footprint")
    assert r["status"] == "skipped"
    assert "not a pass" in r["note"]


def test_a_rule_area_that_leaves_copperpour_allowed_is_not_a_keepout(tmp_path):
    """SR-1106: a switcher keep-out (SR-496) deliberately keeps ``copperpour
    allowed`` — it bars victim routing without deleting the return plane. A
    board carrying one and no pour-barring area has nothing stopping the pour
    over the radiator, which is the same verdict as drawing none at all. It
    used to raise TypeError instead, so any board with both a switcher and an
    antenna crashed the report."""
    switcher = """
	(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") (uuid "k2")
		(hatch edge 0.5)
		(keepout (tracks not_allowed) (vias not_allowed) (pads allowed)
			(copperpour allowed) (footprints allowed))
		(name "SW_KEEPOUT")
		(polygon (pts """ + _rect(0, 0, 20, 20) + """)))"""
    res = antenna_keepout_report(_board(tmp_path, extra_items=switcher),
                                 antenna_ref="AE1")
    r = _rule(res, "antenna_keepout_matches_footprint")
    assert r["status"] == "fail"
    assert r["drawn_bbox"] is None
    assert "copperpour ALLOWED" in r["note"]
    assert _rule(res, "antenna_keepout_declared")["status"] == "fail"


def test_overreach_tolerance_is_honoured(tmp_path):
    slightly = (_HINT[0] - 0.3, _HINT[1], _HINT[2], _HINT[3])
    board = _board(tmp_path, keepout=slightly)
    assert _rule(antenna_keepout_report(board, antenna_ref="AE1"),
                 "antenna_keepout_matches_footprint")["status"] == "pass"
    assert _rule(antenna_keepout_report(board, antenna_ref="AE1",
                                        overreach_tol_mm=0.1),
                 "antenna_keepout_matches_footprint")["status"] == "fail"


# --- C3: nothing may intrude on the keepout ---------------------------------

def test_ground_track_through_the_keepout_is_an_intrusion(tmp_path):
    board = _board(tmp_path, keepout=_HINT, extra_items="""
	(segment (start 4.5 7) (end 15.5 7) (width 0.25) (layer "F.Cu")
		(net 2) (uuid "s1"))""")
    r = _rule(antenna_keepout_report(board, antenna_ref="AE1"),
              "antenna_keepout_clear")
    assert r["status"] == "fail"
    assert r["counts"]["track"] == 1
    assert r["intruders"][0]["net"] == "GND"


def test_the_antennas_own_feed_is_not_an_intrusion(tmp_path):
    """The feed MUST cross the keepout to reach the radiator, and once inside
    it has no reference plane — on the asset tag the last 3.3 mm of feed is
    part of the radiating structure by design. Flagging it would make the rule
    fire on every correct antenna."""
    board = _board(tmp_path, keepout=_HINT, extra_items="""
	(segment (start 4.5 7) (end 15.5 7) (width 0.25) (layer "F.Cu")
		(net 1) (uuid "s1"))""")
    r = _rule(antenna_keepout_report(board, antenna_ref="AE1"),
              "antenna_keepout_clear")
    assert r["status"] == "pass", r["intruders"]
    # ...but the allowance is derived, not hardcoded: override it and the same
    # track is reported.
    r2 = _rule(antenna_keepout_report(board, antenna_ref="AE1",
                                      allow_nets=()), "antenna_keepout_clear")
    assert r2["status"] == "fail" and r2["counts"]["track"] == 1


def test_a_track_outside_the_keepout_is_not_reported(tmp_path):
    board = _board(tmp_path, keepout=_HINT, extra_items="""
	(segment (start 20 20) (end 30 20) (width 0.25) (layer "F.Cu")
		(net 2) (uuid "s1"))""")
    assert _rule(antenna_keepout_report(board, antenna_ref="AE1"),
                 "antenna_keepout_clear")["status"] == "pass"


def test_via_and_clear_rule_skips_without_a_keepout(tmp_path):
    r = _rule(antenna_keepout_report(_board(tmp_path, keepout=None),
                                     antenna_ref="AE1"),
              "antenna_keepout_clear")
    assert r["status"] == "skipped"


# --- plumbing ---------------------------------------------------------------

def test_unknown_antenna_ref_warns_and_does_not_pretend(tmp_path):
    res = antenna_keepout_report(_board(tmp_path, keepout=_HINT),
                                 antenna_ref="NOPE")
    assert res["warnings"] and "fp_poly" in res["warnings"][0]
    assert _rule(res, "antenna_keepout_declared")["status"] == "skipped"


def test_rule_selection_and_validation(tmp_path):
    board = _board(tmp_path, keepout=_HINT)
    res = antenna_keepout_report(board, antenna_ref="AE1",
                                 rules=("antenna_keepout_clear",))
    assert set(res["rules"]) == {"antenna_keepout_clear"}
    with pytest.raises(ValueError, match="unknown rules"):
        antenna_keepout_report(board, antenna_ref="AE1", rules=("nope",))


def test_every_rule_carries_its_citation(tmp_path):
    res = antenna_keepout_report(_board(tmp_path, keepout=_HINT),
                                 antenna_ref="AE1")
    assert set(ANTENNA_RULES) == set(ANTENNA_CITATIONS)
    for name, r in res["rules"].items():
        assert r["cite"] == ANTENNA_CITATIONS[name]
    c = res["counts"]
    statuses = [r["status"] for r in res["rules"].values()]
    assert c["rules_pass"] == statuses.count("pass")
    assert c["rules_fail"] == statuses.count("fail")
    assert c["findings"] == len(res["findings"])


def test_enrolled_into_check_rf_structure_layout(tmp_path):
    """SR-583 slice C asks for these to live under the SR-95 check surface — but
    **opt-in**, which is that module's stated convention. A board with no
    antenna must not grow three permanently-skipped rules; naming an
    ``antenna_ref`` is what switches them on."""
    from kicad_mcp.analysis.rf_rules import (
        ALL_RULES,
        RULES_WITH_ANTENNA,
        check_rf_structure_layout,
    )
    for name in ANTENNA_RULES:
        assert name in RULES_WITH_ANTENNA
        assert name not in ALL_RULES, "must not fire on non-antenna boards"

    board = _board(tmp_path, keepout=None)
    plain = check_rf_structure_layout(board, f_max_hz=2.5e9, nets=["RF_ANT"])
    assert not [n for n in plain["rules"] if n in ANTENNA_RULES]

    auto = check_rf_structure_layout(board, f_max_hz=2.5e9, nets=["RF_ANT"],
                                     antenna_ref="AE1")
    assert auto["rules"]["antenna_keepout_declared"]["status"] == "fail"
    assert auto["antenna_ref"] == "AE1"
    assert any(f["rule"] == "antenna_keepout_declared"
               for f in auto["findings"])

    # Asked for by name but with nothing to point them at: skipped, not passed.
    named = check_rf_structure_layout(
        board, f_max_hz=2.5e9, nets=["RF_ANT"],
        rules=("antenna_keepout_declared",))
    r = named["rules"]["antenna_keepout_declared"]
    assert r["status"] == "skipped" and "no net" in r["note"]

    with pytest.raises(ValueError, match="unknown rules"):
        check_rf_structure_layout(board, f_max_hz=2.5e9, rules=("nope",))


# --- the real board ---------------------------------------------------------

@pytest.mark.skipif(not ASSET_TAG.exists(), reason="asset-tag board not present")
def test_asset_tag_reproduces_the_hand_measured_deviations():
    """The regression that matters. ``design/pcb_antenna_verification_2026-07-28``
    measured this board's keepout against TI's ``Dwgs.User`` outline BY HAND,
    before these rules existed: 1.45 mm short in +x, and 5.05 mm of overreach
    on the opposite edge (the note calls it '-y' in its own frame; KiCad's y is
    down, so it is +y here — same 5.05 mm).

    That board's antenna measured 2.787 GHz against a 2.45 GHz target."""
    res = antenna_keepout_report(ASSET_TAG, antenna_ref="E1")
    assert res["geometry"]["radiator_graphics"] == 1, (
        "SWRA117D's radiator is ONE 53-point fp_poly; if this is 0 the "
        "graphic-copper parse regressed and the antenna is invisible again")
    assert res["geometry"]["recommended_keepout_bbox"] == [4.85, 2.75,
                                                           20.05, 7.95]

    m = res["rules"]["antenna_keepout_matches_footprint"]
    assert m["status"] == "fail"
    assert m["shortfall_mm"]["+x"] == pytest.approx(1.45, abs=1e-3)
    assert m["overreach_mm"]["+y"] == pytest.approx(5.05, abs=1e-3)

    # The radiator's +x tip is left outside the drawn keepout, so the pour
    # reaches it -- the same defect seen from the other rule.
    d = res["rules"]["antenna_keepout_declared"]
    assert d["status"] == "fail" and 0.9 < d["coverage"] < 1.0

    # The feed is allowed; nothing else intrudes.
    assert res["rules"]["antenna_keepout_clear"]["status"] == "pass"
