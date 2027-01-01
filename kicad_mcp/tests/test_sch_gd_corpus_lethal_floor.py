"""Corpus-WIDE lethal/HARD floor — the zero-ratchet the user directive requires.

User directive (2026-06-10, kickoff §USER DIRECTIVE): visible wire defects must
become NON-EXISTENT. The first mechanism gap found: the scorecard's
lethal/HARD-(0,0) contract only covers its own fixture subset, so a corpus
fixture outside it can ship MEASURED LETHALS with a green suite —
``i2c_bidir_ports`` ships 2 ``inter_net_wire_crossing`` today.

This gate closes the hole: EVERY corpus fixture's production-selected emit must
score lethal/HARD == (0, 0). A fixture that cannot reach the floor yet is a
NAMED ``xfail(strict=True)`` work item below — visible red-by-design, never
silent. Fixing it flips the xfail to a hard pass (strict xfail forces the
removal of the marker — the ratchet).

Cost class: one fixed-combo emit per fixture via the verification emit cache
(same as the fast golden gate), so this is NOT slow-marked.

Frame (SR-628): the floor asserts on ``shipped_lex`` — the SHIP serialization
(``golden.SERIALIZE_KW`` + faithful ``driven_power_nets``, the exact final-emit
args build_project/build_sch ship) — never on the selector's cheap score-frame
``serialized_lex``. The two diverge wherever a final-emit fix is load-bearing
(tps65263 when SR-628 landed: 3 HARD on the selector frame, 1 in the artifact —
and SR-1429 later withdrew that last one too), and a floor that reds a fixture for
a defect the user never sees records a fiction in ``KNOWN_LETHAL_CARRIERS``.

SR-2368 took the same step once more: ``shipped_lex`` now scores the golden's own
text (``golden.emit_shipped`` — ``selection.ship_build`` plus every ship-only
serialize rung), rather than re-assembling the ship frame over the raw build.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden as gh
from kicad_mcp.authoring.sch_gd.verification.invariants import load_spec, shipped_lex
from tests import _withheld_data
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)
from tests.util.rebind import rebind_everywhere

ALL_FIXTURES = gh.list_fixtures()

# Named work items: fixtures whose production emit carries a lethal/HARD defect
# NO candidate combo currently clears. Each entry must cite what ships and why;
# fixing the emitter flips the strict xfail red→green and the entry is deleted.
#
# i2c_bidir_ports: RATCHETED 2026-06-13. Its 2 LETHAL inter_net_wire_crossing
# (the SDA-climbs-past-the-+3V3/GND-escape crossing) are cleared by the
# ``pullup_column`` lever (pin the pull-up fan cluster to its clean seed so the
# force-directed solver can't scatter it). Production lex now (0, 0); the floor
# locks at zero with NO carriers. See registry.py + glue.py pullup_column and
# design/sch_gd_item7_i2c_crossing_findings_2026-06-13.md.
KNOWN_LETHAL_CARRIERS: dict[str, str] = {
    # crystal_damping_r: DELETED 2026-07-28 (SR-431 fixed) — its 2 standing HARDs
    # were the osc frame's XTAL arc verticals crossing the 'mcu_osc' title
    # text_box; ``serialize._expanded_subsystem_boxes`` now lifts the title
    # strip clear of wires that cross it (gated on an actual strip
    # intersection, so strip-clean sheets stay byte-identical). Measured
    # (0,2,5,2) → (0,0,5,2). The 3.04 mm cap-GND glyph pierce the 07-21 entry
    # also cited no longer reproduces on main.
    #
    # debug_header_cortex10 + tps25810: DELETED 2026-07-28 (SR-443 fixed) — the
    # wire-hygiene ``power_glyph_column_bus`` actor (glue.py) bonds a connector's
    # STRICTLY ADJACENT same-net GND pads with a segmented bus and keeps one
    # glyph, clearing the dense_anchor_cluster HARD both carried
    # (debug_header_cortex10 (0,1,13,4)→(0,0,14,4); tps25810
    # (0,1,12,4)→(0,0,13,3)).
    #
    # tps65263: RE-ENROLLED on the merge with main (2026-09-11). SR-1429's
    # withdrawal below is CORRECT and stands — its dense_anchor_cluster HARD was
    # a phantom and this branch removes it. What did not survive is the
    # CONCLUSION that the fixture graduates: measured on the merged tree,
    #
    #     main alone  (0, 2, 5, 27)   label_inside_body 2.3 mm2 + dense_anchor_cluster
    #     this merge  (0, 1, 5, 27)   label_inside_body 2.3 mm2
    #
    # so SR-1429 really does take it 2 HARDs -> 1. The survivor is a DIFFERENT
    # defect from either story on this list: not SR-443's VIN label-column (gone)
    # and not dense_anchor_cluster (withdrawn), but `label_inside_body`, which
    # main's SR-1535 promoted out of cosmetic ("structural pin labels on compact
    # bodies"). main never had to confront it because THIS entry was masking it;
    # deleting the entry unmasked it. The merge REVEALED this HARD, it did not
    # create it.
    #
    # NB tps65263 costs ~28 min for ONE _run_once; budget before re-measuring.
    # tps65263: DELETED 2026-11-04 (SR-2368) — its HARD was floor-frame-only. The
    # floor used to score the RAW build; the shipped sheet (the golden:
    # ``selection.ship_build`` + every ship-only serialize rung) reads
    # (0, 1, 13, 12) -> (0, 0, 6, 21) on main 87bf13a9.
    # SR-1429's withdrawal, kept verbatim because it is still the reason
    # dense_anchor_cluster no longer fires here:
    # tps65263: DELETED 2026-09-06 (SR-1429) — the HARD was never real. Its four
    # 'VIN' label anchors sit one per pin at the symbol's own 2.54 mm pin pitch,
    # and the 1.82 mm-tall glyphs leave +0.72 mm of clear air between adjacent
    # rows; the render shows white space, not a stack. `dense_anchor_cluster`
    # flagged it because the discriminator was the cluster's ASPECT RATIO — one
    # axis under 2 mm — with no term for spacing at all, so it fired identically
    # on overlapping glyphs and on 4 mm of air. SR-1429 measures the adjacent-glyph
    # gap instead. Ship lex (0,1,4,29) -> (0,0,4,29), with NO emitter change:
    # this is SR-1031's stated definition of done, met by fixing the ruler.
    # (tps25810 DELETED here too by SR-443 — its 3-anchor GND column is exactly
    #  the connector same-net run the new actor bonds; (0,1,12,4)→(0,0,13,3).)
    # ENROLLED 2026-07-28 (SR-628 → tracked as SR-656): moving the floor onto the
    # ship frame exposed the divergence's OTHER direction — these three were
    # HARD-clean in the selector frame but the final-emit settings
    # (horizontal_fields et al.) widen text AFTER every scoring gate has run,
    # shipping a real label_over_annotation nothing re-checks. Newly EXPOSED,
    # not newly introduced.
    #
    # ALL THREE ARE GONE as of 2026-08-15 — SR-656 is done on this list, but it
    # took two independent fixes and they must not be confused:
    #
    #   four_sided_chip           DELETED by SR-656 itself. The ship-frame-only
    #                             label_over_annotation HARD is cleared by
    #                             ``serialize._repair_ship_annotation_overlaps``
    #                             — a bounded, text-only, score-gated repair
    #                             pass inside the ship serialization (trigger =
    #                             the actually-scored ship-frame defect, so
    #                             defect-free sheets stay byte-identical).
    #                             Measured (0,1,10,3)→(0,0,10,3); render-verified
    #                             (renders/schematic/2026-08-05/656_ship_annotation_repair/).
    #
    #   i2c_bidir_ports           DELETED by SR-930's combo regen (PR SR-956), NOT
    #   bus_with_third_consumer   by the repair pass. SR-915's sibling-pitch fix
    #                             moved SELECTION on both, and the newly
    #                             recorded combos clear the ship-frame HARDs on
    #                             their own: i2c_bidir_ports
    #                             {port_labels, power_glyph_avoid_pierce},
    #                             bus_with_third_consumer +port_labels.
    #                             Netlist GREEN in the production frame on both;
    #                             render-verified
    #                             (renders/schematic/2026-08-13/930_combo_regen/).
    #
    # ⚠ i2c_bidir_ports carried an interim SR-951 body_overlap entry on this
    # branch, measured against the PRE-SR-956 combo ({pin_anchor, port_labels,
    # power_avoid_wires}). That combo is no longer what production picks, and at
    # the recorded one the body_overlap does not reproduce. Re-measured on the
    # merged tree 2026-08-15 — see this PR for the numbers.
    # ENROLLED 2026-08-05 (SR-820). These two were DESELECTED from the fast gate in
    # ``.github/ci_deselect.py`` — invisible rather than named. Both are here now
    # with the measurement that says no candidate combo clears them, so the
    # ratchet (``test_known_carriers_still_carry``) owns them instead.
    #
    # lt8640: DELETED 2026-09-06 (SR-1429) — the same phantom as tps65263, and the
    # numbers in the old entry are the tell: the three 'VIN' labels sat at
    # x=135.89 / 147.32 / 157.48, i.e. with gaps of 11.43 and 10.16 mm. Nothing
    # was stacked. `dense_anchor_cluster` fired only because the cluster's
    # narrow axis was 0.0 mm (three anchors on one y), which the detector read
    # as "piled" without ever measuring the distance between them.
    #
    # This is worth reading twice, because the entry it replaces spent 32
    # candidate combos proving no lever could clear the HARD, and then specified
    # an emitter work item ("this cap bank wants a VIN rail with per-cap stubs")
    # to fix a defect that did not exist. Ship lex (0,1,0,9) -> (0,0,0,9) with
    # no emitter change at all.
    #
    # lt8640: re-enrolled 2026-09-19 for SR-1547's LETHAL ``power_glyph_on_label``
    # (C3's GND glyph drawn on the 'VIN' label of the input-cap row), with the
    # definition of done "move the glyph off the label, then delete this entry".
    # DELETED by SR-2857: ``refine_glyph_pierce`` — the pass that turned that glyph
    # onto the label (rot 270, pierce 1 -> 0) — now holds ``power_glyph_on_label``
    # on the sheet as it ships, so it takes the 180 turn instead. Shipped lex
    # (1, 0, 2, 7) -> (0, 0, 3, 7); the SOFT is the glyph's stub under the same
    # label's text (``label_over_foreign_wire``). Same recorded combo.
    #
    # tps546c25's entry DELETED by #521. It named three HARDs (a wire_through_body on
    # L1's top edge and two label_on_connector_strip). The sheet now ships none:
    # (0, 0, 7, 18), the same under main's recorded combo and the one PR #488 records.
    # (flasher_astable's entry DELETED 2026-08-28 — SR-1251's definition of done.
    #  It was added on 2026-08-28 with the combo golden that first made the
    #  fixture measurable at all: (1, 2) — the cross-coupling
    #  inter_net_wire_crossing at (191.77,110.49) plus two SR-443-class
    #  label_over_annotation. The ``cross_coupled_pair`` recognizer stacks the
    #  two halves and PLACES the transistors, and all three go: the shipped
    #  emit is (0, 0), below the hand gold's own (0, 1). The SR-1237 measurement
    #  that pointed here stays true — 144 jogged draw variants all carried the
    #  crossing, because drawing vocabulary cannot move a transistor.)
    # (tps59124's entry DELETED 2026-08-23 — SR-920's definition of done, met by
    #  the adjudicated re-record rather than a placement fix: the pick drift
    #  its three declared gates tracked was adjudicated (all three signals) in
    #  favour of the LIVE {derake_body_ride, port_labels}, whose shipped frame
    #  carries NEITHER of the entry's HARDs — ship lex (0,1,45,52) at the stale
    #  recorded combo -> (0,0,46,54) at the re-recorded one, netlist GREEN both
    #  arms. The SR-915 lesson stays true (coincident pin tips are invisible to
    #  every visual detector; only the netlist gates see them) — a cheap
    #  cross-part coincident-pin-tip detector is still worth building.)
    # (lmr33630's entry DELETED 2026-08-23 — SR-877's definition of done: the
    #  inter_net_wire_crossing HEALED on main (candidates: SR-951's
    #  repair-after-every-pass, SR-897's orient rescue rung). Re-measured at the
    #  recorded combo: diag lex (0,0,1,10), ship lex (0,0,10,10), netlist GREEN
    #  in-process both directions. The healed state is gated by the SR-878
    #  derived-frame legibility floor (its lmr33630 baseline is (0,0,1) and
    #  the crossing is a floor kind), so a recurrence goes red in the train's
    #  fast tier. test_known_carriers_still_carry was ALREADY red on this
    #  entry in the 08-22 nightly-heavy remainder shard — the staleness assert
    #  doing its job.)
    # --- SR-1534/SR-1535/SR-1536 re-pricing carriers (2026-09-08) --------------
    # (adp5052 RATCHETED OFF 2026-10-23, SR-2218: SR-2166 (PR SR-2214, b32e516e)
    #  made the refine frames refuse a power-glyph move onto label text, and
    #  adp5052's refine then took different nudges (C16 leaves the R7/FB4 jam)
    #  that removed its label_inside_body HARD. Shipped lex (0, 0, 7, 21).
    #  test_known_carriers_still_carry went red on it in the 10-23 orphan lane.)
    # (bq25622_charger RATCHETED OFF 2026-11-08, SR-2502: SR-2465 (SR-2419, 00f2c798)
    #  cleared its label_inside_body HARD. Shipped lex (0, 1, 8, 10) -> (0, 0, 8, 11).
    #  led_single_sink + mosfet_gate_drive went stale in the same merge.
    #  test_known_carriers_still_carry went red on it in the 11-08 orphan lane.)
    # (led_single_sink RATCHETED OFF 2026-11-08, SR-2502: SR-2465 (SR-2419, 00f2c798)
    #  cleared its HARD. Shipped lex (0, 1, 3, 0) -> (0, 0, 3, 1).)
    # lm2662: DELETED 2026-11-04 (SR-2368) — its HARD was floor-frame-only. The
    # floor used to score the RAW build; the shipped sheet (the golden:
    # ``selection.ship_build`` + every ship-only serialize rung) reads
    # (0, 2, 1, 2) -> (0, 0, 1, 2) on main 87bf13a9.
    # (lmr33630 RATCHETED OFF 2026-12-02, SR-3173: SR-3169 (SR-3138, 8abf0b47) added
    #  fb_divider through the SR-599 rescue rung with the lane arrangement, and
    #  the re-posed sheet carries none of the entry's HARDs or its
    #  power_glyph_on_label LETHAL. Shipped lex (0, 1, 2, 10) -> (0, 0, 0, 2).
    #  test_known_carriers_still_carry went red on it right after the merge.)
    # (lt3045 RATCHETED OFF 2026-11-25, SR-2933: SR-2839 (4fa4cd71) re-recorded its
    #  selection {port_labels} -> {} and its L3 gate refuses the PGFB conversion
    #  that put a pin label under the GND glyph, so neither the label_inside_body
    #  HARD nor the power_glyph_on_label LETHAL ships. Shipped lex
    #  (1, 1, 2, 16) -> (0, 0, 3, 11). test_known_carriers_still_carry went red
    #  on it in the slow tier.)
    "ltm4644": (
        "SR-1534/SR-1535/SR-1536 (2026-09-08): the production ruler now prices real "
        "ink — shipped lex (0, 2, 84, 11): HARD label_inside_body 0.58 mm² @(119.5,115.0); "
        "HARD label_inside_body 0.58 mm² @(119.5,120.0).  "
        "Emission is byte-identical to the pre-SR-1534 canon (the rules are OFF "
        "in score_pool); clearing it is the refine-pass adoption lane, measured "
        "net-worse on 2026-09-08 (21 emissions moved, 13 worse on the eyeball "
        "lens) and so deferred. "
        "SR-1547 (2026-09-12): POWER_SYMBOL x LABEL is priced — a rail glyph drawn on a foreign "
        "net's"
        "label text is LETHAL power_glyph_on_label (production only; emission byte-identical, "
        "selector frame unchanged). Clearing it is the same refine-pass adoption lane (SR-1548). + "
        "LETHAL power_glyph_on_label x2 @(108.7,92.2) / (109.2,94.6): GND glyphs on the "
        "VOUT1-labelled wire, 2.55 + 2.90 mm² of text — shipped lex now (2, 2, 84, 11). "
        "SR-1596 (2026-09-19): the pick MOVED, and the seam was the SR-102 RESCUE, not the "
        "selector — the registry pick was the LETHAL-free {} and the rescue's "
        "interior_pin_labels rung composed the sheet that draws those two glyphs. The "
        "rescue-side ship-frame LETHAL floor declines that rung. Now {} at shipped lex "
        "(0, 8, 83, 11): 2 LETHAL + 2 HARD traded for 8 HARD label_inside_body, which is "
        "exactly the HARDs the reverted rung existed to clear. Lexicographically the right "
        "way round; clearing the 8 without manufacturing a misread is SR-1548's lane."
    ),
    # (mosfet_gate_drive RATCHETED OFF 2026-11-08, SR-2502: SR-2465 (SR-2419, 00f2c798)
    #  cleared its HARD. Shipped lex (0, 1, 0, 2) -> (0, 0, 0, 3).)
    "opamp_difference": (
        "SR-1534/SR-1535/SR-1536 (2026-09-08): the production ruler now prices real "
        "ink — shipped lex (0, 1, 5, 5): HARD label_over_label 3.35 mm² @(144.2,93.4). "
        "Emission is byte-identical to the pre-SR-1534 canon (the rules are OFF "
        "in score_pool); clearing it is the refine-pass adoption lane, measured "
        "net-worse on 2026-09-08 (21 emissions moved, 13 worse on the eyeball "
        "lens) and so deferred. "
        "SR-1547 (2026-09-12): POWER_SYMBOL x LABEL is priced — a rail glyph drawn on a foreign "
        "net's"
        "label text is LETHAL power_glyph_on_label (production only; emission byte-identical, "
        "selector frame unchanged). Clearing it is the same refine-pass adoption lane (SR-1548). + "
        "HARD power_glyph_on_own_net_label @(155.6,99.3): the V- flag printed over its own V- "
        "label, 100 % obscured (judge: hard) — shipped lex now (0, 2, 5, 5)."
    ),
    # (regulator_with_fb_and_indicator RATCHETED OFF 2026-11-09, SR-2529: SR-2352
    #  (PR SR-2360, 7d560083) re-drew it — the only merge since the 11-08 ratchet
    #  that moved its emit golden — and neither the label_inside_body HARD nor
    #  the GND-over-VOUT LETHAL ships. Shipped lex (1, 1, 4, 2) -> (0, 0, 5, 2).)
    "tps59124": (
        "SR-1534/SR-1535/SR-1536 (2026-09-08): the production ruler now prices real "
        "ink — shipped lex (0, 1, 3, 51): HARD label_inside_body 2.60 mm² @(134.3,117.1). "
        "Emission is byte-identical to the pre-SR-1534 canon (the rules are OFF "
        "in score_pool); clearing it is the refine-pass adoption lane, measured "
        "net-worse on 2026-09-08 (21 emissions moved, 13 worse on the eyeball "
        "lens) and so deferred."
    ),
    # usb_front_end_c: DE-LISTED by SR-2326 (2026-10-31). Its six VBUS label_over_label HARDs
    # came from C2 resolving to the jack J1 (decoupler_snap's subsystem tier took the first
    # mate in net-node order); a connector is now that tier's last resort, so C2 resolves to
    # the ESD chip U2. Shipped lex (0, 6, 31, 15) -> (0, 0, 19, 16) at {}.
    # --- SR-1547 POWER_SYMBOL x LABEL carriers (2026-09-12) --------------------
    # instrumentation_amp de-listed by SR-1705: its only HARD was the V- flag's keep-out box over its
    # own coincident "V-" label; the kicad-cli SVG shows 0 shared ink (0.07 mm gap) -> graze.
    # lt8640s de-listed by SR-1991: its one LETHAL (the C7 GND triangle on pin 6's VIN label,
    # 2.86 mm²) is the glyph-on-a-stuck-label case ``refine_glyph_off_label`` re-stubs; the
    # shipped lex is now (0, 0, 3, 16).
    # timer_555_pwm: DE-LISTED by SR-2326/SR-2352. connection_aware_orient no longer
    # proposes a GND-up decap and a 2-pin rail that loops round a body falls back to
    # glyphs; shipped lex (0, 3, 8, 7) -> (0, 0, 9, 2) at {decap_anchor,
    # decap_power_hop, label_outward_justify, port_labels, power_avoid_wires}
    # (re-measured on the merge with main 00f2c798). Blind judge: head, both orders.
    # tps546c23: DELETED 2026-11-04 (SR-2368) — its HARD was floor-frame-only. The
    # floor used to score the RAW build; the shipped sheet (the golden:
    # ``selection.ship_build`` + every ship-only serialize rung) reads
    # (0, 1, 7, 19) -> (0, 0, 6, 22) on main 87bf13a9.
    # tps56a37: DELETED 2026-11-04 (SR-2368) — its HARD was floor-frame-only. The
    # floor used to score the RAW build; the shipped sheet (the golden:
    # ``selection.ship_build`` + every ship-only serialize rung) reads
    # (0, 1, 9, 11) -> (0, 0, 9, 11) on main 87bf13a9.
    # (tps61235's entry DELETED 2026-09-19 — SR-1596's definition of done for this
    #  fixture. Its ONLY defect was the SR-1547 LETHAL power_glyph_on_label
    #  1.15 mm² @(121.0,110.0) — the VIN label under the GND glyph — and the
    #  selector MANUFACTURED it: {pin_anchor} shipped (1, 0, 10, 14) while the
    #  default {} build ships (0, 0, 10, 11). The whole-pick ship-frame LETHAL
    #  floor declines the pick, so the fixture reaches (0, 0) and the floor
    #  locks it there. Its _SOFT_COSMETIC_FLOOR row moved 9/14 -> 10/11 with
    #  the pick: +1 soft, -3 cosmetic.)
    # SR-1552 (2026-09-13): the connector-strip structural_pin_label demotion is priced
    # by ink under the production ruler (label_on_connector_strip: SOFT touch, HARD at
    # >= 3.5 mm² of text over the strip), and an own-net-axis glyph drawn INSIDE a
    # compact body (>= 3.0 mm² of glyph box) is HARD power_symbol_inside_body.
    # Emission byte-identical, selector frame unchanged — clearing them is the same
    # adoption lane (SR-1548). Each HARD below is a re-tiered cosmetic (the fixture's
    # COSMETIC slot fell by the same count), verified against the SR-1553 judge's crop.
    # bias_string: DELETED 2026-11-04 (SR-2368) — its HARD was floor-frame-only. The
    # floor used to score the RAW build; the shipped sheet (the golden:
    # ``selection.ship_build`` + every ship-only serialize rung) reads
    # (0, 1, 0, 1) -> (0, 0, 0, 1) on main 87bf13a9.
    # dual_ldo_power_tree: DELETED (#366) — its HARD was VDD_3V3 printed across the
    # Conn_01x03 strip that stood for U1. The spec names KiCad's LDO symbols now:
    # shipped lex (0, 1, 0, 9) -> (0, 0, 3, 1).
    "signal_chain_3block": (
        "SR-1552: shipped lex (0, 2, 0, 3): HARD label_on_connector_strip 4.65 mm² "
        "@(166.4,99.7) and @(201.9,117.5) — SIG_AMP printed across the Conn_01x04 and "
        "Conn_01x03 strips (judge: hard x2)."
    ),
    # (tps7h4012's entry DELETED 2026-11-23, SR-2845: the legibility refine's
    # power-stub keep-out moved its pick to {connection_aware_orient, pin_anchor},
    # shipped lex (0, 0, 3, 13).)
    # SR-1813 (2026-10-06): `annotation_over_foreign_body` is priced on the
    # caption's DRAWN GLYPH BAND inside the part, not on the two keepout boxes.
    # Both entries below are a re-tiered COSMETIC — each fixture's cosmetic slot
    # fell by exactly one — and both were already the corpus's worst measured
    # annotation defect: SR-1802's `kicad-cli sch export svg` oracle reads
    # 0.10154 mm² of real shared ink (design/data/sch_gd_1802/
    # nearmiss_body_x_caption.csv) where the area gate read 0.4458 mm² of box
    # and demoted it for being 0.054 under the 0.5 mm² threshold.
    #
    # Emission is byte-identical and the selector frame is unchanged: the rule
    # is behind `detect_ink_overlaps`, which `scoring.SELECTOR_INK_RULER` keeps
    # OFF and every emission-deciding `diagnose(..., ink_overlaps=False)` call
    # pins OFF (101/101 identical digests on both frames, SR-1813).
    #
    # NOT emitter work this lane can finish: SR-1781 built a caption-collision
    # pass, ran it over all 101 shipped poses, and detects AND declines both of
    # these precisely — `Cl1` and `Y1` are inside the OSCILLATOR TEMPLATE's
    # frozen set (SR-951), and the need is 1.88 mm in x, well under one grid step.
    # The template moves `Cl1` 13 mm and rotates it 0 -> 270, so the pose that
    # puts the plates through the glyphs is the template's. The fix is SR-1947 (a
    # template knowing its own captions' size when it poses); these entries are
    # deleted when it lands.
    "crystal_damping_r": (
        "SR-1813: shipped lex (0, 0, 0, 1) -> (0, 1, 0, 0): HARD "
        "annotation_over_foreign_body 0.039 mm² of glyph band @(135.9,107.3) — "
        "Cl1's Reference drawn inside Cl2's Device:C, whose two 0.508 mm plates "
        "run through the bottom of \"Cl1\" and amputate the tails of the l and "
        "the 1, so Cl1 / C11 / Cll are indistinguishable (read at 2400 dpi; the "
        "only finding in SR-1802's whole corpus census a human called UNREADABLE). "
        "Template-owned — see the SR-1947 note above."
    ),
    # crystal_lse_32k: DELETED 2026-11-04 (SR-2368) — already HARD-clean on main
    # 87bf13a9 in BOTH frames (old floor frame and shipped sheet both (0, 0, 4, 1)):
    # the SR-1813 graze no longer reproduces, so the slow
    # ``test_known_carriers_still_carry`` ratchet was red on it.
}


def _scored_lex(fx: str, combo: dict):
    """``shipped_lex`` of ``fx``, or the emit's own error when it cannot score.

    ``shipped_lex`` returns None on ANY failure, so a fixture whose vendor symbol
    this checkout does not redistribute (bq25622, tps25810 cite
    Ultra Librarian exports, THIRD_PARTY_NOTICES.md) read as "could not score".
    Re-emitting raises the ``SymbolNotFound``, which ``conftest`` turns into a skip
    where the file is withheld (#131); any other cause fails with its traceback."""
    spec = load_spec(fx)
    lex = shipped_lex(spec, combo)
    if lex is None:
        gh.emit_shipped(spec, combo)
    return lex


@pytest.mark.parametrize("fx", ALL_FIXTURES)
def test_corpus_lethal_hard_floor(fx):
    if fx in KNOWN_LETHAL_CARRIERS:
        pytest.xfail(f"named work item: {KNOWN_LETHAL_CARRIERS[fx]}")
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    lex = _scored_lex(fx, combo)
    assert lex is not None, f"{fx}: emit failed to serialize/score"
    assert lex[:2] == (0, 0), (
        f"{fx}: production emit ships lethal/HARD {lex[:2]} (full lex {lex}) — "
        f"the corpus floor is ZERO (user directive 2026-06-10); if no candidate "
        f"clears it, add a NAMED entry to KNOWN_LETHAL_CARRIERS with the defect "
        f"and the planned fix — never ship it silently")


@pytest.mark.slow
def test_known_carriers_still_carry():
    """The xfail list can't go stale: every named carrier must still actually
    carry a lethal/HARD defect (strict-xfail semantics done by hand, since
    pytest.xfail() inside the test body is always non-strict).

    ``slow`` (SR-602/SR-629): this re-emits EVERY carrier live, and enrolling
    tps65263 put a single ~28-minute ``_run_once`` in the loop (measured
    1717 s; the tier is documented as 1-9 s/fixture — that cost is SR-629). Left
    unmarked it would add ~half an hour to the default suite and to nightly.

    It therefore moves to the ``slow`` tier, which nightly-heavy runs daily
    (``-m "freerouting or bbox or slow"``). NOTE the tradeoff: nightly.yml
    selects ``not slow``, so this ratchet no longer runs there — its coverage is
    now exactly as good as nightly-heavy's health. Fixing SR-629 is what earns
    the marker back off.
    """
    for fx, why in KNOWN_LETHAL_CARRIERS.items():
        spec = load_spec(fx)
        if _withheld_data.missing_for_spec(spec):
            # ltm4644 cites a vendor symbol the public repository leaves out
            # (SR-3571): it cannot be built here, so it is not evidence either
            # way. Its entry stays, checked wherever the file is present.
            continue
        combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
        lex = shipped_lex(spec, combo)
        assert lex is not None and lex[:2] != (0, 0), (
            f"{fx} no longer carries a lethal/HARD defect ({lex}) — RATCHET IT: "
            f"delete its KNOWN_LETHAL_CARRIERS entry so the floor locks at zero "
            f"(was: {why})")


def test_floor_scores_the_ship_frame(monkeypatch):
    """SR-628 regression: the floor's scoring helper (``shipped_lex``) serializes
    with EXACTLY the final-emit args build_project/build_sch ship
    (``golden.SERIALIZE_KW``) plus the faithful ``driven_power_nets`` — never the
    selector's intermediate frame — and leaves the emit memo unpoisoned (the ship
    frame's relocate passes mutate geometry in place; a poisoned cache would
    silently skew every later consumer in the same process).

    SR-896: the non-poisoning half is asserted at the CACHE seam, not against a
    caller-held handle. ``cached_run_once`` now returns a private deep copy, so
    "the local ``res`` is unchanged" is true no matter what ``shipped_lex`` does
    and would be a control that cannot fail. Re-reading the memo AFTER the call
    and comparing to the pre-call snapshot is the assertion with teeth."""
    from kicad_mcp.authoring.sch_gd import serialize as ser_mod
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.verification.golden import SERIALIZE_KW

    fx = "rc_lowpass"
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    spec = load_spec(fx)

    # SR-2368: the scored text now comes from ``golden.emit_shipped``, which
    # serializes with ``serialize`` (the string writer); ``ship_build``'s own
    # label-flip scoring passes call it too, in their A4 scoring frame. The
    # LAST call is the one whose text is scored — the next test makes the
    # stronger "exactly the golden's text" assertion.
    calls: list = []
    real = ser_mod.serialize

    def spy(geometry, parts, catalog, **kw):
        calls.append(kw)
        return real(geometry, parts, catalog, **kw)

    rebind_everywhere(monkeypatch, ser_mod, "serialize", spy)

    def _memo_snapshot():
        """Geometry fingerprint of what the memo hands the NEXT consumer.
        ``id(p)`` is deliberately absent: every read is a fresh copy now, so
        object identity legitimately differs and only the VALUES may not."""
        r = cached_run_once(spec, combo)
        return ([(p.sym_at, tuple(p.stub)) for p in r.geometry.power_symbols],
                len(r.geometry.wires))

    res = cached_run_once(spec, combo)
    before = _memo_snapshot()

    lex = shipped_lex(spec, combo)
    assert lex is not None
    assert calls, "shipped_lex never serialized"
    captured = calls[-1]

    for k, v in SERIALIZE_KW.items():
        assert captured.get(k) == v, (
            f"shipped_lex serialized with {k}={captured.get(k)!r}, ship frame "
            f"requires {v!r} — the floor is scoring a frame the user never gets")
    assert captured.get("destack_escape_rings") is True, (
        "SR-1710: build_project and the goldens pass destack_escape_rings=True; "
        "shipped_lex must too, or the floor misses the ship-only rungs")
    assert captured.get("driven_power_nets") == getattr(
        res, "driven_power_nets", frozenset()), (
        "shipped_lex must serialize the faithful driven_power_nets emission")

    assert _memo_snapshot() == before, (
        "shipped_lex poisoned the emit memo — the next cached_run_once consumer "
        "would score already-relocated geometry (SR-896)")


def test_floor_scores_the_golden_text(monkeypatch):
    """SR-2368: ``shipped_lex`` scores EXACTLY the text the golden records
    (``golden.emit_fixed``) — the shipped build, ``selection.ship_build``
    included — not a re-assembly of the ship frame over the raw build.

    ``bias_string`` is the discriminating fixture: ``ship_build`` moves its
    sheet (SR-2209's struck-label flip), so the raw build serialized the same way
    is a DIFFERENT text. Measured on main 87bf13a9 with the old floor frame:
    raw build (0, 1, 0, 1), shipped sheet (0, 0, 0, 1) — the floor named a HARD
    no user receives."""
    from kicad_mcp.authoring.sch import boundary_score as bs_mod
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once

    fx = "bias_string"
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    spec = load_spec(fx)
    golden_text = gh.emit_fixed(fx, combo)
    assert gh._serialize(cached_run_once(spec, combo)) != golden_text, (
        f"ship_build no longer moves {fx}'s sheet — pick another fixture, or "
        f"this test cannot tell the raw build from the shipped one")

    scored: list = []
    real = bs_mod.score_schematic

    def spy(path, *a, **kw):
        scored.append(Path(path).read_text())
        return real(path, *a, **kw)

    rebind_everywhere(monkeypatch, bs_mod, "score_schematic", spy)
    lex = shipped_lex(spec, combo)
    assert lex is not None
    assert scored and scored[-1] == golden_text, (
        "shipped_lex scored a sheet that is not the golden's emit — the floor "
        "is gating a build no user receives (SR-2368)")


# --- SR-1261: the SOFT/COSMETIC floor, corpus-wide ----------------------------
#
# The aesthetic ratchet (`_GD_FLOOR` in test_sch_gd_scorecard.py) covers 16 of
# the 101 corpus fixtures. The other 85 were gated ONLY by the lethal/HARD
# contract above, so a fixture outside the 16 could drift from (0,0,5,3) to
# (0,0,40,60) with a green suite — the regression would be invisible. This
# freezes every fixture's CURRENT soft/cosmetic as its own floor and ratchets
# both directions, which turns the 85 from unmeasured into non-regressing.
#
# FRAME: `shipped_lex`, exactly like the lethal/HARD floor above — the SHIP
# serialization the user actually receives, never the selector's cheap
# score-frame. SR-628 measured the two diverging wherever a final-emit fix is
# load-bearing, and a soft floor on the selector frame would freeze a fiction.
#
# RECORDED 2026-09-04 on main @ c235d238, i.e. AFTER SR-1290 flipped
# `drop_hidden_pin_names` to the production default. That ordering is the whole
# reason this lane waited: before the flip, 673 of the corpus's 1103 SOFT were a
# keepout for pin-name text KiCad never draws, and freezing them would have
# written 61 % phantoms into the contract and made SR-1290 read as a mass
# regression. Corpus totals here: SOFT 430, COSMETIC 614.
#
# COST: 101 fixtures in 11.5 min wall, mean 6.8 s/fixture, measured — one
# fixed-combo emit each through the verification emit cache, the same cost class
# the lethal/HARD floor above declares. In-process the cache is already warm
# from that floor, so the marginal cost of this gate is the SCORING only. The
# kickoff's estimate of a nightly lane came from the scorecard's auto-select
# path (SR-940: 25-51 min for ONE fixture), which is not the path either floor
# takes. `tps7h4012` alone is 365 s of the 11.5 min.
# SR-1464 (2026-09-06): five cells re-recorded DOWN after the ship-frame repair
# learned to fix a part's own Reference-over-Value self-stack (bq25622_charger,
# lt3045, mcu_dec_bank, tps546c23, usb_front_end_c: cosmetic -1 each — the
# inline caption clears a sub-threshold graze the stacked one carried).
#
# RE-RECORDED 2026-09-06 (SR-1429), four rows marked `# SR-1429` below. Removing the
# `dense_anchor_cluster` false positives changes which lever combo the selector
# picks on some fixtures, which changes the emit, which moves these tiers. Both
# arms measured on the same rows, clean `main` @ d3e7112f vs the branch:
#
#   ltm4644    (84, 13) -> (76, 12)   SOFT -8, COSMETIC -1
#   tps25810   (13,  2) -> (12,  2)   SOFT -1
#   tps61088   ( 2, 13) -> ( 2, 15)   COSMETIC +2
#   tps7h4012  ( 3, 19) -> ( 3, 24)   COSMETIC +5
#
# Corpus-wide that is HARD -3, SOFT -9, COSMETIC +15. The improvements are
# ratcheted in the SAME edit as the rises, which is SR-1421's lesson — recording
# only the rises would let the wins evaporate on the next change.
#
# SECOND PASS, same issue: `ltm4644` and `tps61088` were re-scored AGAIN after
# their combo goldens were regenerated, because this floor scores `shipped_lex`
# at the RECORDED combo and removing the phantom HARDs changed which combo the
# selector picks (ltm4644 {interior_pin_labels} -> {}, tps61088 -/+ four levers).
# At the new picks they read (76,17) and (2,21) rather than (76,12) and (2,15).
# Recording the OLD numbers would have frozen a frame production no longer
# emits — SR-628's mistake — so the order matters: regen the combo goldens FIRST,
# then re-measure this table.
#
# ⚠ Worth a look, not a blocker: on `ltm4644` the OLD combo was BETTER in the
# ship frame (76,12) than the one the selector now picks (76,17). The selector
# minimises its own cheap `serialized_lex`; this floor asserts `shipped_lex`,
# and the two frames diverge (SR-628). SR-1429 did not introduce that — it only
# changed which combo wins — but it is a live example of the divergence.
# RE-RECORDED 2026-11-04 (SR-2368) on main 87bf13a9, rows marked `# SR-2368`.
# `shipped_lex` used to serialize the RAW build itself and skipped
# `selection.ship_build` (SR-2124 / SR-2209) plus the ship-only serialize rungs added
# after SR-1710 (SR-2003, SR-2077, SR-2167, SR-2314, net_intent). It now scores the golden's
# own text (`golden.emit_shipped`), so the floor reads what a user receives. 29 of
# 101 fixtures move on this lens; 17 of them on `ship_build` alone. Every move is
# down except ONE: `level_shifter` cosmetic 1 -> 2, a `sub_threshold_graze` from
# SR-2167's ship-only `turn_stacked_flags` — already in the golden, newly seen.
# Five carriers' HARDs were floor-frame-only and their entries are deleted
# (bias_string, lm2662, tps546c23, tps56a37, tps65263); their rows here are the
# shipped values. Carriers that stay, re-measured (lethal, hard, soft, cosmetic):
#   lmr33630   (0,1,1,10) -> (0,1,0,10)    lt3045      (1,1,4,12) -> (1,1,3,12)
#   lt8640     (1,0,2,8)  -> (1,0,2,7)     ltm4644     (0,8,76,6) -> (0,4,76,11)
#   mosfet_gate_drive (0,1,1,2) -> (0,1,0,2)   opamp_difference (0,1,5,6) -> (0,1,5,5)
#   timer_555_pwm (0,3,8,6) -> (0,2,8,7)   tps546c25   (0,3,13,11) -> (0,2,9,12)
#   tps59124   (0,2,15,39) -> (0,1,8,44)   tps7h4012   (0,1,10,13) -> (0,1,3,15)
# RE-RECORDED 2026-11-24 (SR-2840) on main 76960b6a, 44 rows marked `# SR-2840`, all
# DOWN, SOFT only. `shipped_lex` now reads through `invariants.READER_LENS_KWARGS`:
# a wire that ENDS on a pin's own tip is not `wire_over_pin_text` for the 0.635 mm
# that name's keepout overhangs its tip. Nothing emitted moved — all 101 goldens
# are byte-identical at their recorded combos and the in-emission scorer calls
# keep the bare defaults — so each row is the SAME sheet read without the phantom.
# All 249 `wire_over_pin_text` on the corpus were this; corpus SOFT 427 -> 178, no
# LETHAL / HARD / COSMETIC slot moves, no row rises. `ltm4644` (a named carrier,
# so this gate skips it) also reads 76 -> 30, but its row was already stale
# ((84, 11) against a shipped (76, 13)) and is left alone rather than half-fixed.
_SOFT_COSMETIC_FLOOR: dict[str, tuple[int, int]] = {
    # Re-recorded 2026-09-08 on the merged tree through
    # scripts/soft_cosmetic_floor_1261.py for SR-1534/SR-1535/SR-1536: the ink-priced
    # production ruler (emission is byte-identical; the rows that move are
    # re-tiered cosmetics).
    # SR-2218: first ASSERTED value — (4, 32) was recorded while adp5052 was a
    # named carrier, and carriers skip this gate, so it never ran. Soft 4 -> 7
    # and cosmetic 32 -> 21 accrued unasserted between 09-08 and 10-23; they
    # are NOT attributed to one commit. Recorded as shipped so it ratchets now.
    # SR-2761: (4, 21) -> (5, 21). The PVIN5 run off C's pin tip no longer runs
    # back up the pin (wire_along_own_pin HARD gone); the corner it turns at now
    # meets the PVIN5 label from the side, and the label pass re-justifies it:
    # one label_on_connector_strip SOFT. Declared trade, eyeballed; SR-2822.
    "adp5052": (5, 20),  # SR-2368: (7, 21) -> (4, 21), scored on the shipped sheet
    "ams1117": (0, 1),  # SR-2104: -1 cosmetic, zero-length port-label stub no longer drawn
    "back_to_back_fet": (0, 5),  # #443: (0, 7) -> (0, 5), the strip caption repair
    "bias_string": (0, 1),  # SR-2368: (0, 1) -> (0, 1), scored on the shipped sheet
    "bjt_current_mirror": (0, 1),  # SR-1742: -2 cosmetic, fields drawn beside their part
    # SR-2840: soft 3 -> 0, read through the own-pin-tip reader lens (same sheet)
    "boot_strap_button": (0, 0),
    # SR-2840: soft 3 -> 0, read through the own-pin-tip reader lens (same sheet)
    "boot_strap_pulldown": (0, 0),
    # SR-2840: soft 3 -> 0, read through the own-pin-tip reader lens (same sheet)
    "boot_strap_pullup": (0, 0),
    # SR-1742: 11/11 -> 11/14 is a SELECTION move, not an emit regression. With
    # R1's Value drawn on the side it was written for (it used to run back
    # across R1, into the SCL port label: a selector-frame label_over_annotation
    # HARD that vetoed port_labels on main), the registry now takes
    # {label_outward_justify, port_labels}: six more nets named (BTST, REGN,
    # BAT, VBUS, SDA, SCL) for +3 cosmetic. The recorded-combo emit alone is
    # 11/12 (+1 cosmetic, a Value grazing a wire).
    # SR-2210: (11, 12) -> (13, 10), scorer only (emit canon-identical): the SCL wire
    # run along SDA's text and the GND wire along VPULL's (kicad-cli SVG: 2.28 of
    # 3.21 mm and 1.91 of 5.50 mm of ink) are label_over_foreign_wire, not grazes.
    # SR-2420: (13, 10) -> (12, 11), a tier trade: a half-grid reroute SR-2375 vetoed
    # now takes its clean on-grid twin (one SOFT gone, R-value field nearer a wire).
    # SR-2352: (12, 11) -> (12, 12), +1 cosmetic, C7's GND is its own glyph (no loop).
    # SR-2142: (12, 12) -> (12, 8): the bypass row starts past the IC lead
    # (bypass_rail._row_start_mm), so its first caps' captions stop grazing.
    # SR-2840: soft 12 -> 4, read through the own-pin-tip reader lens (same sheet)
    "bq25622": (4, 8),
    # SR-2352: +1 cosmetic, a judged loop removal (head over main, both orders):
    # one 0.015 mm2 Value graze becomes two 0.08 mm2 Reference grazes.
    # SR-2142: (8, 12) -> (8, 8), same row-start change as bq25622.
    # SR-2840: soft 8 -> 1, read through the own-pin-tip reader lens (same sheet)
    "bq25622_charger": (1, 8),
    "bus_with_third_consumer": (0, 0),  # #914: (0, 1) -> (0, 0), a label reads to its free side
    "common_source_amp": (0, 1),
    "compensation_network": (0, 0),
    # SR-1813: both crystal_* rows are now DORMANT — the fixtures joined
    # KNOWN_LETHAL_CARRIERS (a re-tiered cosmetic became a HARD
    # annotation_over_foreign_body), and this gate skips a named carrier. The
    # measured values on the branch are (0, 0) and (4, 1), each one cosmetic
    # lower; the committed numbers are kept as recorded so that deleting the
    # carrier entry when SR-1947 lands restores a ratchet, rather than leaving
    # the rows to be reinvented.
    "crystal_damping_r": (0, 0),
    "crystal_load_caps": (0, 0),  # SR-2353: 100nF value moved off U1 pin-1 lead
    # SR-2840: soft 4 -> 0, read through the own-pin-tip reader lens (same sheet)
    "crystal_lse_32k": (0, 1),  # SR-2368: (4, 2) -> (4, 1), scored on the shipped sheet
    "crystal_rotated": (0, 2),  # SR-1742: -4 cosmetic, fields drawn beside their part
    "current_source": (0, 1),
    # SR-2840: soft 13 -> 6, read through the own-pin-tip reader lens (same sheet)
    "debug_header_bdm26": (6, 2),  # SR-2369: 2 cosmetic grazes were float-noise bbox touches
    # SR-2840: soft 14 -> 4, read through the own-pin-tip reader lens (same sheet)
    "debug_header_cortex10": (4, 2),
    # SR-2840: soft 6 -> 2, read through the own-pin-tip reader lens (same sheet)
    "debug_header_updi3": (2, 2),
    "diff_pair_mirror": (0, 5),
    "dual_ic_star_ground": (0, 0),
    # #366: KiCad's LDO symbols for the two strips: 1 HARD and 6 cosmetic gone, 3 soft new —
    # VDD_3V3 on the pin names VO and VI, which a strip does not print, and a wire at VI.
    # (3, 1) was read on the combo recorded for the strips. The engine picks another one for
    # these symbols (the golden follows now): one graze more, and the captions stand apart.
    "dual_ldo_power_tree": (3, 1),  # #914: (3, 2) -> (3, 1), new pick {align_decaps}
    "ferrite_bead_pi": (0, 1),  # SR-2368: (0, 3) -> (0, 2), scored on the shipped sheet
    "flasher_astable": (0, 3),  # SR-1742: -1 cosmetic, fields drawn beside their part
    # SR-1534-SR-1536: the VCC flag's bbox text zone over C1 re-tiered to a graze.
    # SR-2352: (0, 3) -> (0, 2), C3 rail-up beside pin 10 (re-measured on the
    # merge with main 00f2c798).
    "four_sided_chip": (0, 1),
    # SR-2840: soft 4 -> 0, read through the own-pin-tip reader lens (same sheet)
    "hysteresis_comparator": (0, 2),
    # SR-3166: (0, 6) -> (1, 3). R1 is seated at the SDA pin and SDA is a wire:
    # 4 `sub_threshold_graze` go, a `critical_attach_far` SOFT (Cdec's +3V3 lead)
    # and a `same_net_power_symbol_overlap` cosmetic come.
    # SR-3564: (1, 3) -> (1, 7), re-recorded on the side comb's sheet (R1, R2, R3
    # stood on their pins' rows; SDA, SCL and INT all wires, 0 nets on labels,
    # was 1). 4 more `sub_threshold_graze` and 1 more
    # `same_net_power_symbol_overlap` come, `structural_pin_label` goes; the ink
    # lens loses its `label_crossed_by_foreign_wire` SOFT (2 -> 1). Judge: head,
    # both orders.
    "i2c_bidir_ports": (1, 5),
    # SR-2840: soft 4 -> 0, read through the own-pin-tip reader lens (same sheet)
    "i2c_pullup_pair": (0, 0),
    "indicator_not_anchored": (0, 2),
    # SR-2840: soft 12 -> 6, read through the own-pin-tip reader lens (same sheet)
    "instrumentation_amp": (6, 3),  # SR-2382: (12, 6) -> (12, 4), supply flags turned sideways
    "lc_output_filter": (0, 1),
    # SR-2840: soft 3 -> 0, read through the own-pin-tip reader lens (same sheet)
    "ldo_3v3_board": (0, 2),
    # SR-1742: -2 cosmetic, fields drawn beside their part; SR-2104: -2, zero-length
    # port-label stubs no longer drawn
    # SR-2840: soft 6 -> 0, read through the own-pin-tip reader lens (same sheet)
    "led_bank4": (0, 6),
    # SR-2502: (3, 0) -> (3, 1), a tier trade: SR-2465 (SR-2419) turned its HARD into a
    # cosmetic, so it left KNOWN_LETHAL_CARRIERS and this floor now sees it.
    # SR-2840: soft 3 -> 1, read through the own-pin-tip reader lens (same sheet)
    "led_single_sink": (1, 1),
    # SR-1711: de-listed from KNOWN_LETHAL_CARRIERS — ships (0, 0, 3, 2). The GND glyph
    # at D1's cathode now sits beside the emission arrows, not through them (render
    # checked); the residue is a cosmetic structural_pin_label touch. Was (3, 1),
    # stale behind the carrier skip.
    # SR-2840: soft 3 -> 0, read through the own-pin-tip reader lens (same sheet)
    "led_single_source": (0, 1),
    "level_shifter": (0, 0),  # SR-2368: (0, 1) -> (0, 2), scored on the shipped sheet
    # SR-2368: (0, 5) -> (1, 2), scored on the shipped sheet; SR-3292: trunk pass, blind-judged 9-0-1
    "lm2662": (1, 0),
    # SR-3173: (0, 6) -> (0, 2) — inert while lmr33630 was a lethal carrier;
    # SR-3169 re-posed the sheet.
    # SR-3441: (0, 2) -> (2, 6), a deliberate RISE. The side comb's rich plan wires
    # BOOT and SW (ink HARD 2 -> 0: both ``label_struck_by_own_wire`` go) and
    # hangs the two VIN decouplers at 58 and 69 mm, which is the two SOFT
    # ``critical_attach_far``; the four cosmetics are ``sub_threshold_graze``.
    # The keep rule holds LETHAL and HARD and lets SOFT move for a wire; the
    # blind judge tied (orders disagree), controls clean.
    "lmr33630": (2, 5),
    # SR-2933: (2, 15) -> (3, 11) — inert while lt3045 was a lethal carrier; it
    # left KNOWN_LETHAL_CARRIERS (shipped (0, 0, 3, 11)), so this floor now sees it.
    # SR-3437: (3, 11) -> (3, 10), the side comb wires ILIM, PG and SET.
    # SR-3292: (3, 10) -> (3, 6), the trunk pass labels ILIM (judged a tie, clean controls).
    # #443: (3, 6) -> (3, 5), the side comb's slots past U1's pin-name strip.
    "lt3045": (2, 4),
    # SR-1429 on the MERGE: (1, 9), measured — one SOFT inter_net_label_overlap
    # (0.61 mm², the GND glyph touching a second 'VIN' label at 149.6,87.8) that
    # main's own ruler prices and its carrier xfail was masking. The row is
    # inert while lt8640 is enrolled above; recorded so it is not a guess if the
    # entry ever comes off.
    # SR-2155: (1, 9) -> (2, 8) — the GND glyph drawn onto the PWR_FLAG at
    # (165.1, 57.15) re-priced cosmetic -> SOFT power_glyph_pileup; emit unchanged.
    # SR-2857: live again (lt8640 left KNOWN_LETHAL_CARRIERS). Measured (3, 7), a
    # tier trade on the shipped sheet, (1, 0, 2, 7) -> (0, 0, 3, 7): the LETHAL
    # power_glyph_on_label is gone and the turned glyph's stub runs under that
    # label's text (SOFT label_over_foreign_wire). Cosmetic 8 -> 7 was already so
    # on main; the row was not being read.
    # #129: (3, 7) -> (4, 9), a re-pick bought on the HARD tier — eye lex
    # (0, 5, 4, 7) -> (0, 2, 4, 9) once annotation_over_annotation priced HARD;
    # blind-judged for the new sheet (Opus, both orders).
    # #438: (4, 9) -> (3, 8): SW and VIN read outward past longer GND stubs.
    # #443: (3, 8) -> (3, 6), the fb_divider lane seat R3 past U1's pin-name strip.
    "lt8640": (3, 4),
    # SR-2461: -1 cosmetic, INTVCC walked off BST's wire (was (3, 12), SR-2104)
    # SR-3292: trunk pass, blind-judged 9-0-1
    "lt8640s": (3, 7),  # #443: (3, 9) -> (3, 7), the strip caption repair
    "ltm4644": (84, 11),
    "max38641": (1, 2),  # SR-3245: (2, 6) -> (1, 2), the wire-first rescue wires SW
    # SR-2840: soft 8 -> 2, read through the own-pin-tip reader lens (same sheet)
    "mcu_dec_bank": (2, 3),  # SR-2104: -2 cosmetic, zero-length port-label stubs
    # SR-3437: (12, 11) -> (12, 7), the side comb hangs the four pull-ups on their pins
    "mcu_decoupling_congestion": (12, 6),  # SR-2353
    # SR-2509: (0, 0) -> (0, 1). The VDD flag turns left beside the arrow (it pointed
    # down because the placer guarded the name at its pre-SR-2230 spot); its keep-out
    # box meets the glyph's (same_net_power_symbol_overlap), ink 1.41 mm clear in the
    # SVG, blind judge TIE in both orientations. Accepted deliberately.
    "mcu_quad_decoupling": (0, 0),  # SR-2368: (0, 1) -> (0, 0), scored on the shipped sheet
    # SR-2840: soft 4 -> 1, read through the own-pin-tip reader lens (same sheet)
    "mcu_reset_button": (1, 0),
    # SR-2840: soft 4 -> 1, read through the own-pin-tip reader lens (same sheet)
    "mcu_reset_cap_only": (1, 0),
    # SR-2840: soft 4 -> 1, read through the own-pin-tip reader lens (same sheet)
    "mcu_reset_pullup": (1, 0),
    # SR-2840: soft 7 -> 3, read through the own-pin-tip reader lens (same sheet)
    "mcu_reset_supervisor": (3, 0),
    # SR-2840: soft 4 -> 0, read through the own-pin-tip reader lens (same sheet)
    "mcu_vcap": (0, 0),
    # #366: +2 cosmetic, a CORRECTED CIRCUIT, not an emitter change: D1 was reversed
    # in the spec. DRAIN is now on the LED's left pin, so its label is drawn there
    # (grazes the body's arrows and Rpd's wire) and D1's caption touches Rpd's wire.
    # Then +1 cosmetic: Q1 is KiCad's 2N7002 and no longer a strip, so the sheet is drawn
    # anew (new pick {power_avoid_wires}); the two +12V glyphs meet, 3.27 mm².
    "mosfet_gate_drive": (0, 5),
    # SR-1742: -1 cosmetic, fields drawn beside their part; SR-2104: -1, zero-length
    # port-label stub no longer drawn
    "mosfet_high_side_switch": (0, 0),
    "mosfet_low_side_switch": (0, 0),
    # SR-2840: soft 4 -> 0, read through the own-pin-tip reader lens (same sheet)
    "ne555_astable": (1, 3),   # #336: new fixture
    "opamp_buffer": (0, 0),  # SR-2382: (4, 1) -> (4, 0), supply flags turned sideways
    # SR-2382: (5, 5) -> (5, 4), supply flags turned sideways. SR-2426: (5, 4) -> (5, 3),
    # L3 no longer stacks a second V- label on the port label at the pin tip.
    # SR-2840: soft 5 -> 1, read through the own-pin-tip reader lens (same sheet)
    "opamp_difference": (1, 3),
    # SR-2840: soft 4 -> 0, read through the own-pin-tip reader lens (same sheet)
    "opamp_differentiator": (0, 0),  # SR-2382: (4, 2) -> (4, 0), supply flags turned sideways
    # SR-2840: soft 4 -> 0, read through the own-pin-tip reader lens (same sheet)
    "opamp_integrator": (0, 1),  # SR-2382: (4, 2) -> (4, 1), supply flags turned sideways
    # SR-2352: +1 cosmetic, Cvp's GND loop is now a glyph; SR-3292: trunk pass, blind-judged 9-0-1
    "opamp_inverter": (0, 2),
    # SR-2840: soft 4 -> 0, read through the own-pin-tip reader lens (same sheet)
    "opamp_inverting": (0, 1),  # SR-2382: (4, 2) -> (4, 1), supply flags turned sideways
    # SR-1710: -1 cosmetic, the V- label hangs off the pin's dog-leg, clear of the
    # foreign wire 1.27 mm beside V- (it grazed that wire since SR-1651)
    # SR-2840: soft 4 -> 0, read through the own-pin-tip reader lens (same sheet)
    "opamp_noninverting": (0, 1),  # SR-2368: (4, 3) -> (4, 1), scored on the shipped sheet
    # SR-1710: -1 cosmetic, same V- geometry as opamp_noninverting
    # SR-1742: -1 cosmetic, fields drawn beside their part; -1 cosmetic, the V_IN flag
    # moved onto a stub off R1's tip, off R1's body
    # SR-2840: soft 4 -> 0, read through the own-pin-tip reader lens (same sheet)
    "opamp_sallen_key": (0, 0),  # SR-2368: (4, 2) -> (4, 0), scored on the shipped sheet
    # SR-2840: soft 4 -> 0, read through the own-pin-tip reader lens (same sheet)
    "opamp_summing": (0, 3),  # SR-2368: (4, 5) -> (4, 3), scored on the shipped sheet
    "pi_filter": (0, 1),  # SR-1742: -2 cosmetic, fields drawn beside their part
    "por_rc": (0, 0),
    "push_pull_output": (0, 0),
    # SR-2840: soft 16 -> 11, read through the own-pin-tip reader lens (same sheet)
    "qspi_flash_bootsel": (11, 1),
    # SR-2840: soft 18 -> 13, read through the own-pin-tip reader lens (same sheet)
    "qspi_flash_quad": (13, 1),  # SR-2326 +1/+1 rail-up; SR-2352 -1 cosmetic
    "rc_highpass": (0, 0),
    "rc_lowpass": (0, 0),
    "rc_snubber": (0, 1),
    # SR-2985: VOUT back on U1's pin, horizontal (was (5, 2), SR-2529: first row off the carrier list)
    "regulator_with_fb_and_indicator": (5, 1),
    "same_net_doubled_wire": (1, 3),
    # SR-2840: soft 3 -> 0, read through the own-pin-tip reader lens (same sheet)
    "series_vref": (0, 1),
    "signal_bus_crossing": (0, 1),  # SR-1742: -2 cosmetic, fields drawn beside their part
    "signal_chain_3block": (0, 3),  # SR-1552: 2 cosmetic -> HARD strip
    "source_follower": (0, 2),
    "t_filter": (0, 0),
    # SR-2840: soft 9 -> 4, read through the own-pin-tip reader lens (same sheet)
    # SR-2326/SR-2352: de-listed carrier, see KNOWN_LETHAL_CARRIERS; SR-3292: trunk pass, blind-judged
    # 9-0-1; +SOFT is label_over_pin_text from a new per-pin label
    "timer_555_pwm": (5, 1),
    "tl431_shunt_ref": (0, 3),
    "tlv70033": (0, 0),
    # SR-1547: + SOFT power_glyph_on_own_net_label (the IN1 flag crowds the IN1
    # label). SR-1429 on the MERGE: 14 -> 13, measured — withdrawing the phantom
    # HARD drops the `power_glyph_avoid_pierce` lever from the pick (the
    # selector re-ran and records {decap_anchor, port_labels,
    # label_outward_justify}), and that emit carries one SOFT fewer.
    # SR-1705: the IN1 flag/own-label pair is priced on the flag's DRAWN ink
    # (SVG: 0 shared ink, 0.26 mm gap), so that SOFT becomes a COSMETIC graze:
    # re-measured on the SR-1651+SR-1429+SR-1705 merge as (12, 3), i.e. 13 -> 12 SOFT
    # and 2 -> 3 cosmetic. The tier TRADE is the point; the gate reads the
    # cosmetic rise alone as a regression.
    # SR-2426: (12, 3) -> (12, 2), L3 no longer stacks a second REF label on the
    # port label at the pin tip.
    # SR-2352: (12, 2) -> (12, 3), C2's GND is its own glyph, not a loop round C1.
    # SR-2840: soft 12 -> 5, read through the own-pin-tip reader lens (same sheet)
    # SR-3166: (5, 3) -> (4, 4). R2 moves one lane and REF is a wire: its pin
    # label's `label_over_pin_text` SOFT goes, one `sub_threshold_graze` comes.
    # #1221: (4, 4) -> (4, 3). #915 stands IN1's flag on a wire of its own, off the
    # IN1 label that it grazed; #913 moves the OUT label along its wire.
    "tps25810": (4, 3),
    # SR-2368: (2, 33) -> (6, 22), scored on the shipped sheet. SR-2375: (6, 22) ->
    # (6, 24): the pick drops port_labels once the hygiene passes vet a half-grid
    # run at both roundings; +2 cosmetic (R3's fields read nearer another part).
    # SR-2426: port_labels is back once L3 stops stacking a second BP6 label on
    # the port label at C6's tip, and R3's pair is re-attributed; (6, 24) holds.
    # SR-2505: (6, 24) -> (6, 23). The refine pass now charges a label rotation
    # whose text runs across a foreign wire (``LABEL_TEXT_CROSSING_COST``), so it
    # turns PMB_DATA along its own wire off R4's VIN lead; R4's Value returns
    # beside R4 and R3's GND glyph and fields take their pre-SR-2375 pose. The
    # sheet is the pre-SR-2375 golden except BP6 (rot 90, not 0): its one cosmetic
    # left is a GND glyph grazing that label, below the refine ruler's raw
    # 0.5 mm² floor, so no rotation of BP6 is cheaper there.
    # SR-1956: (6, 23) -> (3, 23), a SELECTION move. The refine's caption × foreign
    # veto plus the decrowd lever's final-frame overlay lens record
    # {cap_caption_decrowd, joint_power_annotation, port_labels} + the rescue's
    # two rungs; re-recorded from the selection gate, judged TIE (Opus, both orders).
    # SR-2461: PMB_DATA back at U1 pin 4, SMB_ALERT off ADDR0, ADDR1 flipped (was (3, 23))
    # SR-3441: (2, 19) -> (1, 14), the side comb's rich plan wires BOOT, AVIN, COMP,
    # FB, PMB_CLK, PMB_DATA and RT.
    # #443: (1, 14) -> (1, 13), the strip caption repair moved a caption off a graze.
    # #443: (1, 13) -> (1, 9), the side comb planned again past the strip it draws.
    "tps546c23": (1, 6),
    # #521: live again (left KNOWN_LETHAL_CARRIERS); the dormant row said (9, 23).
    # #559: (7, 18) -> (7, 20) for HARD 1 -> 0. PMB_ADDR's text ran 0.51 mm into R3 (the
    # old zone stopped short of it); it now reads up from its pin, which also takes it off
    # C9's VOUT. The two cosmetics: its box edge on its own resistor (0.000 mm²) and R3's
    # Reference grazing the T of that VOUT (0.13 mm²).
    "tps546c25": (7, 17),
    # SR-2840: soft 9 -> 4, read through the own-pin-tip reader lens (same sheet)
    # SR-3138: (4, 10) -> (2, 12). The divider's lane arrangement: R4, C6 and C2 in
    # line on their own pin rows, the column past them. SOFT 4 -> 2; the two
    # cosmetics are captions beside the longer runs. PG no longer crosses R2's lead.
    # #443: (2, 12) -> (2, 11), the strip caption repair.
    # #78: (2, 11) -> (1, 7), BOOT - C5 - SW drawn. #942: (1, 7) -> (1, 5) on the symbol
    # this repository makes, with the combo re-selected on it.
    "tps56a37": (1, 4),
    "tps59124": (3, 52),
    # SR-1552: 2 cosmetic -> SOFT strip. SR-1429 on the merge with SR-1709 (2026-09-21):
    # (4, 11) -> (6, 10), a SELECTION move, re-recorded after the selector was
    # re-run and the emit rendered and eyeballed.
    #
    # The history is worth keeping, because this row was deliberately RED for a
    # day. Withdrawing the phantom dense_anchor_cluster HARD moved this fixture's
    # pick onto {connection_aware_orient, pin_anchor, port_labels}, which ships a
    # SR-1547 LETHAL power_glyph_on_label @(144.05,114.82) — the GND glyph over
    # 67 % of the 'COMP' label. SR-1679's ship-frame LETHAL floor could not catch
    # it: that floor only ever compared the pick against `{}`, and tps61088's
    # `{}` carries a `wire_on_body` the pick does not, so the comparison was a
    # TRADE and it correctly declined — never reaching the clean candidate that
    # existed. That is SR-1692, and SR-1709 fixed it by widening the fallback to the
    # closures the selection ALREADY BUILT. Measured on this tree:
    #
    #   {align_decaps, decap_anchor, derake_body_ride}      (0, 0, 6, 10)  <- the pick now
    #   {connection_aware_orient, pin_anchor, port_labels}  (1, 0, 7, 17)     the LETHAL one
    #
    # Rendered at the new pick (renders/schematic/2026-09-21/1429-tps61088-new-pick):
    # no lethal and no HARD marker on the sheet; the glyph is off the label.
    # SR-2368: (6, 8) -> (4, 8), scored on the shipped sheet. #1145: (4, 6) -> (3, 7) with
    # the levers selection picks since #915 moved the PWR_FLAG out of C7; accepted by the
    # owner without a blind-judge round, which is still owed. One SOFT fewer, one cosmetic more.
    # #914: (3, 7) -> (3, 6), R1's VOUT reads away from C3's ground symbol (same levers).
    "tps61088": (3, 6),
    # SR-1596 (2026-09-19): 9/14 -> 10/11 with the pick. The ship-frame LETHAL
    # floor declined {pin_anchor} (which drew a GND glyph on the VIN label) for
    # the default {}, which reaches (0, 0) — +1 soft, -3 cosmetic is what the
    # lethal cost. Re-recorded here because the fixture left KNOWN_LETHAL_CARRIERS
    # in the same commit, so this gate now runs on it for the first time.
    # SR-1705: VIN flag over own label SOFT -> graze (SVG 0 ink, 0.07 mm gap).
    # SR-2155: (9, 12) -> (9, 11) — refine now moves the cap GND off U1's PWR_FLAG.
    # SR-2142: (9, 11) -> (9, 9). The bypass row starts past the IC lead, and the
    # registry's pick moves from {label_outward_justify} to {fb_divider,
    # power_glyph_avoid_pierce}; the two tie in the selector frame at
    # (0, 0, 9, 9). The new pick still draws C2's ``22uF`` on C2's own body
    # (1.29 mm², which no tier counts); under the old pick the row start clears it.
    # SR-2142 (second half): (9, 9) -> (9, 7). Same pick; the VOUT row now starts
    # past the divider column's captions, so ``22uF`` is off C2 and R5's ``100k``
    # is no longer under C2.
    # SR-2840: soft 9 -> 2, read through the own-pin-tip reader lens (same sheet)
    # SR-3292: trunk pass, blind-judged 9-0-1; +SOFT is label_over_pin_text from a new per-pin label
    "tps61235": (3, 5),  # #443: (3, 7) -> (3, 6), the strip caption repair; #915: -> (3, 5)
    # SR-2368: (5, 27) -> (6, 21), scored on the shipped sheet. SR-2375: (6, 21) ->
    # (7, 21): the LX2 run whose half-grid channel touches a foreign pin on one
    # rounding is refused, and the detour that replaces it costs one SOFT.
    # SR-2384: (7, 21) -> (6, 21): L3 takes LX2 as a finishing move (clears every
    # crossing) over the name's BST2, so the sheet is pre-SR-2375 main's again.
    # SR-3292: trunk pass, blind-judged 9-0-1
    # #438: (6, 15) -> (5, 16): VOUT2 reads outward past a longer GND stub (its
    # text no longer enters the part, SOFT out); that GND now grazes C12's vertical
    # SS2 label by 0.46 mm² (sub_threshold_graze, COSMETIC in).
    "tps65263": (5, 16),
    # SR-3138: (3, 13) -> (3, 8). The SR-599 rescue adds fb_divider again (lane seats).
    # #438: (3, 8) -> (3, 7): an SW label reads outward past a longer GND stub.
    # #443: (3, 7) -> (3, 6), the fb_divider lane seats past U1's pin-name strip.
    "tps7h4012": (3, 5),  # SR-2845: pick moved to {connection_aware_orient, pin_anchor}; was (6, 15)
    # SR-2840: soft 4 -> 0, read through the own-pin-tip reader lens (same sheet)
    "transimpedance_amp": (0, 1),  # SR-2382: (4, 4) -> (4, 2), supply flags turned sideways
    # SR-2326/SR-2352: (31, 14) -> (19, 15), C2 resolves to U2, not the jack, and
    # stands rail-up above it: 12 SOFT gone for one cosmetic.
    # SR-2509 on top of SR-2326/SR-2352: (19, 15) -> (19, 16). Once C2 stands above U2
    # the +3V3 flag at C1/U1 takes the same turn as usb_front_end_micro's — off
    # the wire corner, left beside the arrow — and its keep-out box meets the
    # glyph's (same_net_power_symbol_overlap, 3.27 mm2). Blind judge TIE (r2).
    # SR-2800: (19, 16) -> (15, 11). J1's four stacked GND pins draw ONE glyph, left
    # on the tip, where there were four (three of them turned sideways on the pin
    # and one on an L-stub whose leg crossed the four stacked "GND" names: 4 SOFT
    # wire_over_pin_text and 6 cosmetic gone). The net's PWR_FLAG rides that glyph
    # turned to the side, off the pin (+1 cosmetic, the SR-2509 flag-beside-glyph box).
    # SR-2835: (15, 11) -> (12, 11), emission byte-identical. J1's four VBUS pins
    # print one "VBUS" on one point; the pool held four boxes, so the one VBUS
    # label over that word was four label_over_pin_text. One box per drawn name.
    # SR-2840: soft 12 -> 5, read through the own-pin-tip reader lens (same sheet)
    # SR-3292: trunk pass, blind-judged 9-0-1; +SOFT is label_over_pin_text from a new per-pin label
    "usb_front_end_c": (7, 3),
    # SR-2509: (8, 1) -> (8, 2) — the +3V3 flag, same trade as mcu_quad_decoupling.
    # SR-2840: soft 8 -> 2, read through the own-pin-tip reader lens (same sheet)
    "usb_front_end_micro": (2, 1),  # SR-2368: (8, 2) -> (8, 1), scored on the shipped sheet
    # SR-2840: soft 3 -> 0, read through the own-pin-tip reader lens (same sheet)
    "vdda_0r_filter": (0, 0),
    # SR-2840: soft 3 -> 0, read through the own-pin-tip reader lens (same sheet)
    "vdda_bead_filter": (0, 0),
    # SR-2840: soft 3 -> 0, read through the own-pin-tip reader lens (same sheet)
    "vref_caps": (0, 0),
    "wheatstone_bridge": (0, 0),
    "wheatstone_bridge_rail": (0, 0),
    # SR-1711: de-listed from KNOWN_LETHAL_CARRIERS. The VREF flag stands above R1, not
    # inside it (render checked), on a 2.54 mm stub off the pin tip so its label has a
    # point of its own (the flag-on-label graze is gone).
    # SR-2840: soft 8 -> 0, read through the own-pin-tip reader lens (same sheet)
    "window_comparator": (0, 0),
}


@pytest.mark.parametrize("fx", ALL_FIXTURES)
def test_corpus_soft_cosmetic_floor(fx):
    """Every corpus fixture's shipped soft/cosmetic holds its recorded floor.

    TWO-SIDED, matching the scorecard's tier-1 precedent: a RISE is a
    regression, and an IMPROVEMENT also fails so the win is locked in rather
    than passing silently (the SR-986 canary lesson — a ratchet that only guards
    one direction lets a good result evaporate on the next change).

    These numbers are deterministic per code version — the emit is a pure
    function of (spec, combo) — so a failure here always means someone changed
    behaviour, never flake. Re-record deliberately, with the diff reviewed.
    """
    if fx in KNOWN_LETHAL_CARRIERS:
        # Those three ship a named lethal/HARD work item whose fix will move
        # these slots too; ratcheting them here would fight that lane.
        pytest.skip(f"{fx} is a named lethal/HARD carrier — see KNOWN_LETHAL_CARRIERS")
    floor = _SOFT_COSMETIC_FLOOR.get(fx)
    assert floor is not None, (
        f"{fx} has no recorded soft/cosmetic floor — a NEW corpus fixture must "
        f"record one (run scripts/soft_cosmetic_floor_1261.py) so it cannot "
        f"drift unmeasured, which is the hole this gate closes")
    combo = json.loads((gh.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
    lex = _scored_lex(fx, combo)
    assert lex is not None, f"{fx}: shipped_lex could not score the emit"
    obs = (lex[2], lex[3])

    rose = obs[0] > floor[0] or obs[1] > floor[1]
    assert not rose, (
        f"{fx}: soft/cosmetic {obs} rose above floor {floor} — a legibility "
        f"regression the 16-fixture aesthetic ratchet would not have seen")
    if obs != floor:
        pytest.fail(
            f"{fx}: soft/cosmetic IMPROVED {floor} -> {obs}. Update "
            f"_SOFT_COSMETIC_FLOOR to lock the win in.")
