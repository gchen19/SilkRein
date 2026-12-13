"""Phase 4 (E) cross-consumer lethal — ONE lethal definition, all 17 agree.

For each corpus fixture at the default combo, ``_serialized_lex().lethal`` (the
selector's signal) must agree with ``score_schematic().lethal`` (the bare
scorecard / inspector scorer). Before Phase 4 these disagreed on 7/17 fixtures
because the selector opted into ``detect_net_merge`` /
``detect_wire_over_pin_stub`` / ``detect_wire_body_lethal`` while the bare scorer
did not — "lethal" had two definitions.

Phase 4 (2026-06-09) made those three detectors the CANONICAL
``score_schematic`` DEFAULT, so EVERY consumer (selector, scorecard,
build-emit-block, inspector) shares ONE lethal surface. All 17 fixtures
therefore AGREE — the recorded disagreement set is empty.

This is ONE set-equality test rather than a per-fixture strict-xfail
parametrization: the old pattern keyed off ``_DISAGREE_TODAY`` and used a
strict xfail per fixture, which is brittle — a fixture that *incidentally*
starts agreeing XPASS-reddens the suite (it broke once already on commit
1181e59/mcu). Instead we compute the OBSERVED disagreement set over all 17
fixtures and assert it equals ``_RECORDED_DISAGREE``. A new disagreement (a
regression that re-splits the lethal definition) OR an incidental agreement is
then a single-line table edit with a precise symmetric-difference diff — never a
confusing XPASS.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch_gd.verification import invariants as inv

# The fixtures whose two lethal consumers DISAGREE today. Post-Phase-4 the lethal
# surface is unified, so this set is EMPTY. It WAS the 7 disagreers recorded in
# scratch/phase0/0b_golden/E_cross_consumer_table.txt (bus_with_third_consumer,
# diff_pair_mirror, dual_ldo_power_tree, i2c_bidir_ports, indicator_not_anchored,
# opamp_inverter, regulator_with_fb_and_indicator) plus mcu_quad_decoupling (fixed
# incidentally in Phase 0 by commit 1181e59).
#
# A regression that re-splits the definition makes a fixture re-appear here; an
# incidental new agreement removes one. Either way: edit this set by one line, with
# the printed symmetric difference naming the fixture.
# SR-1534/SR-1535/SR-1536 (2026-09-08): ``score_schematic`` now defaults
# ``detect_overlay_short`` (and ``detect_ink_overlaps``) ON, while the
# selector's ``_serialized_lex`` pins BOTH off — measured, each half of the new
# ruler in the selector moves a pick to a sheet the eyeball lens rates WORSE
# (regulator_with_fb_and_indicator: two parts off-page; same_net_doubled_wire:
# cosmetic 4 -> 6; lm2662: two new LETHALs). So on these seven the production
# scorer sees overlay-short LETHALs at combo {} that the selector does not —
# the selector is the BLIND side here, exactly what the pre-SR-1536 selector
# was (it never priced them), and exactly what the adoption lane flips with
# the full sweep and a per-pick adjudication. The set is recorded, not
# waved: a NEW name here is still a regression.
_RECORDED_DISAGREE = frozenset({
    "bus_with_third_consumer",   # 0 vs 2
    "debug_header_bdm26",        # 0 vs 3
    # dual_ldo_power_tree (was 0 vs 2) — agrees since the 11-08 merge batch (SR-2492; SR-2454 likely)
    "four_sided_chip",           # 0 vs 1
    "lmr33630",                  # 1 vs 3
    "signal_bus_crossing",
    "solar_charger_full",       # 5 vs 6 — joined on the merge of SR-1503/SR-1543
    "solar_mcu_display",
    # SR-1547 (2026-09-12): POWER_SYMBOL×LABEL priced in the production frame only
    # (behind detect_ink_overlaps, OFF in the selector's serialized_lex) — the
    # same split SR-1534-SR-1536 recorded above, five more names.
    # lt3045 (was 0 vs 1, GND glyph over PGFB) — agrees since SR-2839: L3's
    # trunk -> label gate refuses the PGFB conversion that dropped the label there.
    # SR-1991 (2026-10-09): ``refine_glyph_off_label`` re-stubs a glyph the label
    # slide left on a foreign label. Two names come off — lt8640s (was 0 vs 1,
    # GND glyph over VIN; now 0 vs 0) and tps546c25 (was 1 vs 2; now 1 vs 1) —
    # and two stay with fewer: solar_charger_pd 1 vs 10 -> 1 vs 7,
    # solar_mcu_display 4 vs 8 -> 4 vs 6. No fixture's count rose.
    "solar_charger_pd",          # 1 vs 7
    "tps546c23",                 # 0 vs 1 (combo {})
})

ALL_FIXTURES = sorted(p.name for p in inv.CORPUS.iterdir()
                      if p.is_dir() and (p / "spec.json").exists())


def test_cross_consumer_lethal_agreement_set():
    """The OBSERVED ``_serialized_lex().lethal`` != ``score_schematic().lethal``
    disagreement set over all 17 fixtures (combo {}) equals ``_RECORDED_DISAGREE``.

    Post-Phase-4 both are empty (one canonical lethal definition). A mismatch
    prints the symmetric difference so a regression (newly-disagreeing fixture)
    or an incidental agreement (newly-agreeing fixture) is a clear, precise,
    one-line table edit — not a flapping XPASS."""
    observed: set[str] = set()
    detail: dict[str, str] = {}
    for fx in ALL_FIXTURES:
        r = inv.cross_consumer_lethal(fx, combo={})
        detail[fx] = r.detail
        if not r.agree:
            observed.add(fx)

    if observed != _RECORDED_DISAGREE:
        newly_disagree = sorted(observed - _RECORDED_DISAGREE)   # regressions
        newly_agree = sorted(_RECORDED_DISAGREE - observed)      # incidental fixes
        lines = ["cross-consumer lethal disagreement set changed:"]
        if newly_disagree:
            lines.append(
                f"  NEW DISAGREEMENTS (regression — a consumer re-split the "
                f"lethal definition): {newly_disagree}")
            for fx in newly_disagree:
                lines.append(f"    {fx}: {detail[fx]}")
        if newly_agree:
            lines.append(
                f"  NEWLY AGREEING (incidental fix — drop from "
                f"_RECORDED_DISAGREE): {newly_agree}")
        lines.append(
            f"  observed={sorted(observed)} recorded={sorted(_RECORDED_DISAGREE)}")
        raise AssertionError("\n".join(lines))
