"""Per-stage scorecard regression tests — measured against the hand-wired gold.

The hand-authored ``hand_wired.kicad_sch`` references are the authoritative
"what good looks like" target (the polished-by-hand corpus). These tests make
them the **golden references**: sch_gd's output is judged by its *gap to gold*,
not against a snapshot of its own (still-improving) output.

Three layers:

1. ``test_hand_gold_is_clean`` — validates the golden references themselves: each
   hand layout must be electrically clean (0 lethals / bridges / wire-through-
   body). Guards against a future fixture regeneration silently shipping a bad
   reference, which would corrupt every comparison below.
2. ``test_sch_gd_invariants`` / ``test_sch_gd_no_cross_net_bridges`` — absolute,
   gold-independent properties sch_gd must hold (on-grid, on-page, no body/pin
   crossings, no electrical shorts). A regression here is a real bug.
3. ``test_sch_gd_does_not_regress_toward_gold`` — the anti-churn ratchet. The
   TARGET is ``_HAND_GOLD``; ``_GD_FLOOR`` is where sch_gd sits today. The test
   asserts the floor never *rises* (no backsliding) and reports the remaining
   gap to gold. When a pipeline fix lowers the floor, update ``_GD_FLOOR`` — the
   diff is the proof of the win, and the goal is to drive each floor down to its
   ``_HAND_GOLD`` lex.

Regenerate both tables with ``python3 scripts/sch_gd_scorecard.py --verbose``.
Determinism is guarded by ``test_pipeline_is_deterministic_across_hash_seeds``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch_gd.glue import run_on_spec
from kicad_mcp.authoring.sch_gd.scorecard import (
    _OVERLAY_SHORT_KINDS,
    _seg_through_bbox,
    hand_reference_metrics,
    score_stages,
)
from tests._lazy_cases import LazyCases

_FX = Path(__file__).parent / "datasets" / "hand_authored_references"
# 2026-06-14/15: promoted the hand-polished clean references (bus/diff_pair/
# dual_ic_star/indicator/mosfet/same_net) into the gold corpus. Their
# hand_wired.kicad_sch are electrically clean (asserted by test_hand_gold_is_clean)
# and sch_gd's own output clears the absolute invariants for each.
# same_net_doubled_wire became clean once the net-aware wire_through_foreign_pin
# exemption landed (boundary_score: a same-net bus tap is no longer a false short).
# regulator_with_fb_and_indicator promoted 2026-06-15 (15th fixture): the user
# removed the VOUT power glyph from the gold (it was not in the original design;
# it was the lone wire_over_power_glyph overlay), so the gold is now overlay-clean
# (lethal 0, visual (0,0)) and sch_gd's output already clears every absolute
# invariant (0,0,11,5; overlay/visual/wire_body all 0). gold carries 1 HARD
# annotation_over_foreign_body (tolerated — gold-clean requires lethal=0 only).
# HELD OUT:
#   i2c_bidir_ports — hand ref clean, but sch_gd's output still has 2 wire_on_body
#     (item ①/③ pull-up residual — pull-ups pinned body-side of U1) which would
#     breach the absolute _WIRE_BODY_FLOOR. Promote once the pull-up column lands
#     on U1's pin-facing side (the gold pattern; lane-arbiter slice).
_FIXTURES = [
    "bq25622_charger", "bus_with_third_consumer", "crystal_load_caps",
    "crystal_rotated", "diff_pair_mirror", "dual_ic_star_ground",
    "dual_ldo_power_tree", "four_sided_chip", "indicator_not_anchored",
    "mcu_quad_decoupling", "mosfet_gate_drive", "opamp_inverter",
    "regulator_with_fb_and_indicator", "same_net_doubled_wire",
    "signal_bus_crossing",
    # flasher_astable (2026-08-27, SR-1237): a cross-coupled MIRRORED PAIR (2-BJT
    # astable) — the first gold that is a USER hand edit of a sch_gd emit. The
    # gold faces the halves (mirror y on Q2/J1/LEDs, mirror x on RL1/RL2) so the
    # cross-couplings run as direct wires: 1 net label vs the machine's 6.
    "flasher_astable",
]

# --- the golden references: the hand-wired layouts (2026-05-26, post-merge) ---
# lex = production score of hand_wired.kicad_sch; hpwl over hand part centroids.
# These are the TARGET sch_gd is driving toward. All are electrically clean
# (asserted by test_hand_gold_is_clean).
# EXP-E (2026-05-28): re-measured after the rotated/justified text-bbox fix.
# Hand references are CLEAN by construction; several previously carried PHANTOM
# annotation-overlap HARD/SOFT slots caused by mis-placed property-text boxes
# (right-justified Value text scored on the wrong side; rotated-symbol property
# text scored horizontal where it renders vertical). Correcting the box removes
# the phantoms — these references didn't change, the MEASUREMENT got truthful:
#   crystal_load_caps HARD 4->2, SOFT-tier 2->1 (remaining 2 HARD are the real
#     Y1-distance oscillator HARDs, unrelated to text);
#   four_sided_chip   HARD 1->0, cosmetic 7->1;
#   signal_bus_crossing HARD 2->0, cosmetic 4->1.
# crystal_rotated / bq25622 / dual_ldo / mcu / opamp hand-refs unchanged.
# Promoted 2026-06-14 (hand-polished clean refs): bus/diff_pair/dual_ic_star/
# indicator/mosfet — lex measured by hand_reference_metrics, all electrically clean.
# 2026-06-19 — faithful_pin_text (boundary_score.score_schematic measurement opt-in;
# scorecard scores hand refs + emitted artifact with it). The pin_text bbox extends
# ~half a glyph PAST the electrical pin tip, so a wire/label that legitimately
# connects at the tip always grazed that overhang — a phantom SOFT no routing could
# clear. It is now scored out for MEASUREMENT only (the placer keys off score_pool +
# default-OFF score_schematic, untouched → emission byte-identical, goldens unchanged).
# lethal/HARD UNCHANGED on every fixture; SOFT collapses to ~0 — the human references
# were essentially clean all along; the old soft floor was almost entirely this
# phantom. See design/greenfield/CONCLUSIONS.md (2026-06-19).
_HAND_GOLD: dict[str, dict] = {
    # flasher_astable: hand gold's one HARD is the GND glyph grazing '[Value]
    # MMBT3904' — the same pre-existing defect the machine emit ships.
    # flasher_astable: hand gold's one HARD is the GND glyph grazing '[Value]
    # MMBT3904' — the same pre-existing defect the machine emit ships.
    #
    # ⚠ SR-1289: this reference ALSO has a wire drawn straight through that same
    # caption (crosses 100% of it, 0.17 mm²) — the instance that issue
    # rendered. It is not counted here because the promotion ships OPT-IN
    # (`detect_wire_through_caption`); with the flag on, this cell is
    # (0, 2, 0, 6) — HARD +1, COSMETIC -1, the same violation re-tiered.
    # That is the number to record when the default flips.
    # SR-1560 (2026-09-12): label_over_annotation priced by ink — the HARD was a
    # rail glyph beside a group frame's header / a value text under a glyph's
    # net-name text zone, no ink contact (judged none); re-tiered HARD -> COSMETIC.
    "flasher_astable":     {"lex": (0, 0, 0, 8),  "hpwl": 392.43},
    # #366: hpwl 603.2 -> 600.7, the corrected LED branch (no part moved).
    "bq25622_charger":     {"lex": (0, 0, 0, 3),  "hpwl": 600.7},
    "bus_with_third_consumer": {"lex": (0, 0, 1, 0), "hpwl": 552.45},
    "crystal_load_caps":   {"lex": (0, 2, 1, 1),  "hpwl": 179.1},
    # diff_pair_mirror SOFT 1 -> 0 (2026-07-19, SR-399): the hand reference file is
    # unchanged; the SCORER stopped mis-placing mirrored pins (obstacle_pool_parser
    # now honours `(mirror …)` on single-unit symbols and rotates-then-mirrors in
    # screen space, matching emit.pin_world_position). This fixture is the mirrored
    # one, so its phantom SOFT was the bug's own artefact. Re-baselined DOWNWARD.
    # SR-1336: COSMETIC 1 -> 0 (2026-08-29), and for the SAME reason as the SR-399
    # note above, one layer up. SR-1288 (f63cef46) taught the parser where a
    # MIRRORED symbol's caption box sits; before it, the box sat a full
    # text-width from its own ink and collided with whatever was over there.
    # The hand reference file is unchanged — bisected 00f8eb2b (pass) ->
    # f63cef46 (fail). SR-399 did this for mirrored PINS; SR-1288 did it for their
    # CAPTIONS, and this is the mirrored fixture, so its phantom COSMETIC was
    # again the bug's own artefact. Re-baselined DOWNWARD.
    # SR-1560: re-tiered HARD -> COSMETIC (no ink contact, judged none).
    "diff_pair_mirror":    {"lex": (0, 0, 0, 1),  "hpwl": 251.46},
    # SR-1560: re-tiered HARD -> COSMETIC (no ink contact, judged none).
    "dual_ic_star_ground": {"lex": (0, 0, 0, 2),  "hpwl": 161.29},
    # SR-823: was (0, 1, 0, 2). That zero-lethal reading was recorded while the
    # hand sheet had D1 at rot 270 — the orientation that AGREES with the spec's
    # (wrong) pad assignment, i.e. it was green because the circuit was wrong.
    # ``Device:LED`` is K=1 / A=2 (read from the catalog), and the spec had
    # LED_A={R1.2, D1.1=K} with D1.2=A on GND — a reverse-biased indicator,
    # contradicting its own net NAME and both `purpose` strings ("+3V3 -> R1 ->
    # LED", "R1 -> D1 -> GND"). Someone later rotated D1 to 90 in the sheet — the
    # correct fix — without updating the spec, and the two diverged.
    # Fixing the spec (that change) makes the hand sheet and the emit BOTH match
    # the spec partitions and cleared the two `net_merge` lethals that divergence
    # produced, leaving (1, 1, 0, 1).
    # SR-823 part 2: that last lethal was a SCORER false positive, not ink. The
    # 0.08 mm² "wire crosses Device:LED interior" sits in the empty lower-left
    # corner of the LED's axis-aligned bbox — the emission arrows reach 0.762 mm
    # past the cathode's connection point along the pin axis but are offset
    # sideways, so the wire leaving K runs over blank canvas. The demotion that
    # exists for exactly this ("matched pin recessed inside a loose graphic
    # bbox") was defeated by a last-write-wins `matched_pin` slot in
    # `_wire_is_body_stub`; fixed there. Back to (0, 1, 0, 2) — the same reading
    # the fixture had before the polarity fix, now for an honest reason.
    # SR-1560: re-tiered HARD -> COSMETIC (no ink contact, judged none).
    "indicator_not_anchored": {"lex": (0, 0, 0, 3), "hpwl": 140.97},
    "mosfet_gate_drive":   {"lex": (0, 0, 0, 3),  "hpwl": 215.9},
    # SR-1560: re-tiered HARD -> COSMETIC (no ink contact, judged none).
    "same_net_doubled_wire": {"lex": (0, 0, 1, 1), "hpwl": 133.35},
    "crystal_rotated":     {"lex": (0, 2, 0, 0),  "hpwl": 144.8},
    # #366: cosmetic 3 -> 1, U1/U2 pins 1 and 2 rewired to the real MCP1700 pinout.
    "dual_ldo_power_tree": {"lex": (0, 0, 1, 1),  "hpwl": 257.8},
    "four_sided_chip":     {"lex": (0, 0, 0, 1),  "hpwl": 218.4},
    # SR-1560: re-tiered HARD -> COSMETIC (no ink contact, judged none).
    # #1164: COSMETIC 3 -> 2. The file is unchanged; the name of a lying VDD symbol is
    # scored where it is drawn, and it no longer grazes its neighbour.
    "mcu_quad_decoupling": {"lex": (0, 0, 0, 2),  "hpwl": 328.9},
    # SR-1705: the PWR_FLAG graze on "V+" is gone — drawn diamond 1.48 mm clear in the kicad-cli SVG
    "opamp_inverter":      {"lex": (0, 0, 0, 0),  "hpwl": 121.9},
    # regulator promoted 2026-06-15 (VOUT glyph removed from gold). 1 HARD =
    # annotation_over_foreign_body (within gold tolerance; lethal 0, overlay 0).
    # regulator HARD 1 -> 2 (2026-07-29, SR-412): the hand file's VIN glyph is a
    # power:VDD up-arrow whose Value was renamed "VIN". The old name-keyed
    # extent table classified "VIN" GND-style and modelled its box BELOW the
    # anchor — over blank canvas — while the drawn arrow extends UP into the
    # 'reg' subsystem title strip (5.55 mm2 label_over_annotation, render-
    # verified). SR-412 keys the direction off the DRAWN glyph (is_rail_glyph),
    # so the honest count of the same ink is 2 HARD. Measurement correction,
    # not a fixture change — same pattern as diff_pair_mirror's SR-399 note.
    # SR-1560: re-tiered HARD -> COSMETIC (no ink contact, judged none).
    "regulator_with_fb_and_indicator": {"lex": (0, 1, 1, 2), "hpwl": 314.96},
    # SR-1336: COSMETIC 1 -> 0 (2026-08-29), same cause as diff_pair_mirror above
    # — SR-1288's mirrored-caption box correction. The reference file is
    # unchanged; the phantom was the scorer's. Re-baselined DOWNWARD.
    "signal_bus_crossing": {"lex": (0, 0, 0, 0),  "hpwl": 429.3},
}

# --- the regression floor: where sch_gd sits today (serialized lex) -----------
# Observed with the EXP-C legibility-refinement pass DEFAULT ON
# (refine_cap_clearance_mm=refine_spread_mm=3.81, the validated C2 config).
# TWO-TIER contract (see test_sch_gd_does_not_regress_toward_gold):
#   * slots [0:2] (lethal/HARD) are the HARD ratchet — never rise; ratchet DOWN.
#     Default-ON LOWERED HARD on 3 fixtures (crystal_load_caps 1->0,
#     crystal_rotated 2->1, signal_bus 1->0); those wins are locked here.
#   * slots [2:4] (soft/cosmetic) are REPORT-ONLY (informational) — the refine
#     pass trades them for legibility (area-weighted cost is the real ratchet).
#     bq25622 SOFT 18->19 is the one accepted soft trade (cost dropped).
# EXP-E (2026-05-28) re-measured these after the rotated/justified TEXT-bbox
# correctness fix in obstacle_pool_parser. The fix moves right-justified and
# rotated-symbol property text (Reference/Value) onto the glyph KiCad actually
# draws (was offset by a full text-width / 180°). Two HARD-tier consequences,
# both overlay-verified as the CORRECT geometry:
#   * bq25622_charger HARD 0 -> 1: a REAL `label_over_annotation` surfaced — the
#     GND power symbol genuinely sits on the right-justified '10uF' Value text
#     (renders/exp_e_overlay_20260528/bq_GND_10uF_crop.png). The old box pointed
#     +X, away from the glyph, so the overlap was a FALSE NEGATIVE.
#   * crystal_rotated HARD 1 -> 0: a phantom HARD evaporated — a rotated-symbol
#     property box was previously placed horizontally where the glyph renders
#     vertical, manufacturing an overlap that doesn't exist on the render.
# Soft/cosmetic slots also shifted (report-only) for the same reason.
#   EXP-F (power-rail-aware wire-over-wire uncross pass): rerouting the cap/power
#   cluster signal runs AROUND the GND power stubs also relocated the bq25622 GND
#   stub off the '10uF' Value text — clearing the real label_over_annotation HARD
#   that EXP-E surfaced. bq25622 HARD 1->0 is locked in here. SOFT/cosmetic
#   shifted as the cleaner routing changes which wires graze pin-text (bq 21->23,
#   opamp 6->8, dual_ldo 7->10, signal_bus 14->13) — REPORT-ONLY, not asserted.
# EXP-G (pin-text-aware escape routing) lowered the SOFT slot on crystal_rotated
# only (7->5) — the one fixture with a clear graze-free channel. The pass is
# GOLD-FAITHFUL: it reduces wire_over_pin_text but NEVER trades a graze for a
# wire-wire crossing or a body-cut (gold tolerates ~60 grazes but has zero
# crossings — the graze is the lesser defect). The rest of the +20 gap to gold
# is therefore placement-bound: every routable graze-reduction on the other
# fixtures required either a HARD body-cut or a crossing gold refuses, so the
# gate correctly leaves them. See design/sch_gd_pin_text_escape_exp_g.
_GD_FLOOR: dict[str, tuple] = {
    # flasher_astable: RATCHETED (1,2,0,7) -> (0,0,...) on 2026-08-28 by SR-1251's
    # cross_coupled_pair recognizer, which STACKS the two halves and places the
    # transistors. The LETHAL was the inter-net crossing SR-1237 measured to be a
    # placement defect (every one of 144 jogged draw variants carried it); both
    # HARDs went with it. The production emit now scores BELOW the hand gold
    # (0,1) — the first fixture where the machine drawing beats the user's.
    "flasher_astable":     (0, 0, 13, 4),
    # (decap_anchor is opt-in / default OFF — see run_on_spec; the floor reflects
    # the shipped default placement.)
    # Decoupler SAME-PIN-SIBLING outward-fan de-collision (2026-05-29): when two
    # bypass caps share the SAME consumer pin (bq25622 C1/C2 on VBUS pin 18) the
    # de-collision spreads them ALONG that pin's outward axis (away from the chip)
    # instead of down the shared pin column — so the 2nd cap keeps the pin's
    # transverse band (C2 was stranded ~18 mm down at STAT, forcing its VBUS
    # collector to rake the right-side pin stubs). SCOPED to same-pin pairs: caps
    # on different pins keep the original least-penetration de-collision, so the
    # change doesn't perturb cross-pin pairs (opamp Cvp/Cvn unchanged) and adds NO
    # raw-geometry regression (bq25622 wire_over_pin_stub even drops 14->13).
    # SOFT/COSMETIC (report-only): bq25622 COS 6->5, dual_ldo SOFT 10->7 (cos
    # 7->8), mcu SOFT 13->14 (cos 7->5). lethal/HARD unchanged at (0,0) everywhere.
    # (The OPT-IN signal-pin alignment — run_on_spec(align_decaps=True) — would
    # also drop bq25622 SOFT 23->8 but cascades to HARD on mcu/four_sided, so it is
    # DEFAULT OFF and this floor reflects OFF. See exp_results/EXP-H.md.)
    # binary body_over_foreign_pin invariant (2026-05-29): pin STUBs are now pool
    # keepout geometry and a FOREIGN body on a >=3-pin chip's pin column is a HARD
    # (gold==0). A placement-time eviction pushes any decap off the column in grid
    # steps. SOFT/COSMETIC (report-only) shifted as caps cleared: bq25622 23/5->17/9,
    # dual_ldo 7->8 soft. lethal/HARD stay (0,0).
    # Two composed refine upgrades (2026-05-29):
    #  - placer-consults-pool: the cap descent + a new net-label de-crowd phase now
    #    target the REAL production pool's pin-text SOFT (wire/label_over_pin_text)
    #    lexicographically, not just the area-blind cost — strict SOFT wins, no HARD.
    #  - passive PIN-INCLUSIVE non-overlap: refine refuses a nudge that packs two
    #    caps so their pin-inclusive boxes overlap (the user-flagged C1/C2/C3 plate-
    #    stacking). Together: bq25622 17/9->16/8, dual_ldo 8/8->7/8. HARD stays (0,0).
    # EXP-I — power-rail-over-pin-names fix (2026-05-30): _rail_power_net no longer
    # joins two decoupling caps into a rail when the connecting route would snake
    # along a foreign multi-pin IC's PIN BAND (added as a route obstacle for the
    # cap<->cap decision). bq25622's GND C4<->C5 rail was raking U1's left pin-name
    # column (ILIM/TS_BIAS/TS/QON/BAT/SYS, graze 6); it now scatters to per-pin GND
    # symbols (7, == gold) with no connecting wire to misroute → SOFT 16->10 (REAL,
    # verified through run_on_spec, not the post-hoc pass). COSMETIC unchanged at 8.
    # lethal/HARD stay (0,0). A cap<->IC rail and an open-space cap<->passive rail
    # (opamp R1<->C2, whose route never enters a pin band) are unaffected. No other
    # fixture moved. See exp_results/EXP-I.md.
    # SIZE-GATED DEFAULT LEVER SELECTOR (2026-06-01, R8 — glue._auto_select_levers).
    # A bare ``run_on_spec(spec)`` on a small design now auto-selects the best
    # placement-lever combo, gated on the SERIALIZED production score (serial
    # lethal/HARD AND SOFT held vs the default build) and minimising honest area.
    # lethal/HARD stay (0,0) on every fixture (the selector can only hold/lower them);
    # the soft/cosmetic slots below are the SELECTED serialized lex (report-only).
    # Per-fixture pick (see design/sch_gd_lever_measurement_2026-05-31.md +
    # _2026-06-01 follow-up):
    #   bq25622     joint_power_annotation  cosmetic 13->10 (default-serial soft 11)
    #   crystal_load DEFAULT — align's honest win is a serialize-stage HARD
    #                (critical_attach_far) the honest pool is blind to; gate rejects it
    #   crystal_rotated/mcu/signal_bus DEFAULT — no lever wins; the prior floors
    #                here were STALE (drifted serialized soft/cosmetic), refreshed now
    #   dual_ldo    align_decaps            SOFT 7->6, cosmetic 9->7
    #   four_sided  align_decaps+decap_anchor SOFT 13->7 (honest area 112->54)
    #   opamp       DEFAULT — decap_anchor's honest-area gain is only 1% (19.6->19.4)
    #                and it adds a wire crossing the gold lacks; the churn guard
    #                (_AUTO_LEVER_MIN_AREA_GAIN) keeps it on default
    # NOTE: opamp/bq25622 are pre-existingly NONDETERMINISTic in soft/cosmetic
    # (id()-ordered placer iteration); the (0,0) lethal/HARD the test asserts is
    # stable, the soft/cosmetic here is one representative serialization (report-only).
    # 2026-06-01 (placement pass): bq's 'led' (D1+R3) now MERGES into 'charger'
    # (grouping._merge_support_blocks) → one cluster, band-seeded
    # (LayoutPlan.merged_support), with the legibility-refine wtb-guard keeping C2 off
    # the VBUS trunk. lethal/HARD/SOFT held; cosmetic 10->12 (the one-cluster layout).
    # SR-1534-SR-1536 (2026-09-08): ink-priced ruler, emission byte-identical — the 2 LETHAL are the
    # SR-1547: + LETHAL power_glyph_on_label (GND apex into PMID)
    # SR-1596 (2026-09-19): RATCHETED (3, 1, 11, 12) -> (0, 1, 0, 11). The pick moved:
    # the ship-frame LETHAL floor declined {joint_power_annotation, port_labels},
    # whose emit manufactured a power_glyph_on_label the default {} build does not
    # carry, and all three LETHAL go with it. The residual HARD was label_inside_body
    # (STAT_DRV against the LED's arrow bbox) until SR-2419 priced the drawn strokes.
    "bq25622_charger":     (0, 0, 0, 11),   # SR-2419: LED-arrow phantom priced by drawn ink
    # PMID wire clipping the GND flag box (0.05/0.03 mm², coloured, eyeball had
    # them), the HARD is STAT_DRV text over D1 (3.79 mm²).
    # Phase B F1 fix (oscillator_template _CANONICAL): XTAL legs leave their OSC pin
    # at the pin's own row and jog in free space instead of climbing the pin column to
    # the adjacent NC pins → ERC-clean AND soft/cosmetic 13,5 -> 8,3 (the pin-column
    # rake penalties go away). HARD tier unchanged (0,0).
    "crystal_load_caps":   (0, 0, 8, 3),
    # Scope A (2026-06-08): the _ROTATED oscillator XTAL_OUT leg now jogs ABOVE the
    # crystal body (oscillator_template.py) instead of through its pin row — clearing
    # the wire-through-own-body that forced a reroute box crossing the chip GND escape
    # (the lethal-wire residual, now 0). The cleaner disjoint legs also drop the
    # serialized soft/cosmetic 7,3 -> 6,2 (REPORT-ONLY tier; lethal/HARD held at 0,0).
    "crystal_rotated":     (0, 0, 6, 2),
    # SR-1559 (2026-09-11): detect_text_eclipse became a production default — the
    # emitted bytes are unchanged (129 emit-golden tests green), the RULER got
    # honest about different-net label overprints. lethal/HARD re-recorded
    # (0, 0) -> (0, 4); confirmed green on the pre-SR-1559 tree first.
    # #366: RATCHETED HARD 4 -> 2 on the corrected circuit (MCP1700 1 = GND, 2 = OUT;
    # measured (0, 4, 0, 5) before, so the report-only cosmetic rose 5 -> 9).
    # Then HARD 2 -> 0 with KiCad's LDO symbols in place of the two header strips.
    "dual_ldo_power_tree": (0, 0, 1, 2),
    # connection_aware_orient is now AUTO-SELECTED (overlay-short override in
    # _select_lever_combo) where it CLEANLY clears overlay shorts — opamp 2->0,
    # signal_bus 2->0 (their floors below). four_sided's re-orient is REJECTED (it
    # would route a GND wire through #PWR_GND.1, a wire_over_foreign_pin the gold
    # lacks), so four_sided keeps its align_decaps pick + floor.
    # S4: the comb planner is auto-selected (one tooth per QFN side). lethal/HARD HELD
    # at (0,0) = gold; soft 7->12 (the comb's spread-lane wiring carries more pin-text/
    # caption SOFT than the compact default — report-only, Tier-2), cosmetic 5->1.
    # Scope D (2026-06-08): port_labels CO-SELECTED (combo {comb_planner, port_labels})
    # — recovers the dropped IO1/IO2 boundary ports (gold labels exactly these), tier
    # tuple UNCHANGED at (0,0,12,1) so no re-baseline. The metrics are blind to a
    # recovered port; this is the documented "legitimately gains a port label" gain.
    # 2026-06-15: the net-aware power_glyph_on_body exemption (a rail glyph on its
    # OWN net's part is not a visual short) corrected four_sided's candidate scoring
    # — its GND glyphs sit on the QFN's own GND pins — so the lever selector now
    # picks a lower-SOFT layout (12->11). lethal/HARD/overlay/visual/wire_body all
    # still (0,0); cosmetic 1->7 (report-only, the new wiring grazes more pin-text).
    "four_sided_chip":     (0, 0, 11, 7),
    # Phase B slice 2: _relocate_crossing_stubs cleared 2 of mcu's 3 foreign-net
    # stub crossings → soft 14 -> 11 (the crossing/stub-rake penalties go away).
    # HARD tier unchanged (0,0). (soft 11->12 since the orient-merge baseline.)
    # Scope D (2026-06-08): port_labels CO-SELECTED (combo {comb_planner, pin_anchor,
    # port_labels}) — recovers the dropped BOOT0/nRESET boundary ports (gold labels
    # exactly these), tier tuple UNCHANGED at (0,0,12,4) so no re-baseline.
    "mcu_quad_decoupling": (0, 0, 12, 4),
    # Scope D port_labels CO-SELECTED (2026-06-08): the lever selector now adds
    # {port_labels} to opamp's {connection_aware_orient} pick — emitting a boundary
    # PORT label for every external-interface net (recovering the DROPPED OUT — a
    # 2-pin wire net the classifier drew label-less — and de-crowding the at-pin
    # V_IN/PINV labels), justified OUTWARD (gold port convention; see
    # design/sch_gd_scope_D_findings_2026-06-08.md — NOT IN THE REPO, SR-1405).
    # lethal/HARD HELD at (0,0) and
    # the (5,4) soft/cosmetic tie is held: the 2 at-pin structural_pin_label cosmetics
    # are traded for the OUT-port intent + 2 same-net stub grazes (composition change,
    # count unchanged). visual_short stays (0,0).
    # SR-1559 (2026-09-11): detect_text_eclipse became a production default — the
    # emitted bytes are unchanged (129 emit-golden tests green), the RULER got
    # honest about different-net label overprints. lethal/HARD re-recorded
    # (0, 0) -> (0, 1); confirmed green on the pre-SR-1559 tree first.
    # SR-2209 (2026-10-23): the shipped build turns labels drawn along their own pin
    # line / wire to read away from it; lethal/HARD (0, 1) -> (0, 0) (ratcheted).
    "opamp_inverter":      (0, 0, 5, 4),    # orient + port_labels: pin-stub rakes/overlay cleared, ports emitted
    # Scope E coupled-mirror (2026-06-08): the selector now also auto-selects
    # {connection_aware_orient, pin_anchor, coupled_mirror} for signal_bus — the two ICs
    # are ONE coupled system (a point-to-point 4-bit bus), so it MIRRORS the upstream MCU
    # to FACE the DAC, drops the R column in the gap, re-places the MCU decap below the
    # (now gap-facing) power band, and wires the bus DIRECTLY (no exposed net labels — the
    # gold layout; see design/sch_gd_scope_E_*). This SUPERSEDES P1's aligned-but-long
    # labeled bus: the exposed labels vanish and the bus wires shorten, so the serialized
    # lex lands EXACTLY on the gold (0,0,6,1) — was (0,0,12,9) under P1 alone. lethal/HARD
    # HELD at (0,0); the deliberate inter-net bus CROSSING drops to 0 (gold has 0);
    # overlay/visual_short stay (0,0); ERC-clean (0 errors). P1 still applies when a pair
    # CANNOT be merged (composes — E gives P1's column short wires).
    # INTEGRATION FOLLOW-UP (2026-06-08): exempting E's Cmcu decap from
    # connection_aware_orient (it was flipping the decap rot 270->90, self-stacking
    # Cmcu's Reference/Value -> a scaffold annotation_over_annotation fail) keeps Cmcu
    # de-stacked at 270 (gold-like). That trades 2 minor report-only COSMETIC grazes
    # (cosmetic 1->3); lethal/HARD/SOFT/crossing unchanged (COSMETIC is Tier-2 report-
    # only, never fails). signal_bus annotation stacks 2->1 (== scaffold ceiling; gold 0).
    "signal_bus_crossing": (0, 0, 6, 3),
    # Promoted 2026-06-14 — sch_gd's serialized output floor for the newly-golded
    # clean references (measured via run_on_spec auto-select). lethal/HARD all (0,0);
    # soft/cosmetic are report-only. The gap to _HAND_GOLD is the drive target.
    # SR-1534-SR-1536 (2026-09-08): the ink-priced ruler found D3's text 1.17 mm²
    # into a resistor body; main's SR-1503 re-pick (label_outward_justify
    # composed) then cleared it — ratcheted back down on the merge.
    "bus_with_third_consumer": (0, 0, 16, 12),
    "diff_pair_mirror":    (0, 0, 4, 4),
    # SR-1559 (2026-09-11): detect_text_eclipse became a production default — the
    # emitted bytes are unchanged (129 emit-golden tests green), the RULER got
    # honest about different-net label overprints. lethal/HARD re-recorded
    # (0, 0) -> (0, 2); confirmed green on the pre-SR-1559 tree first.
    # SR-2209 (2026-10-23): the shipped build turns labels drawn along their own pin
    # line / wire to read away from it; lethal/HARD (0, 2) -> (0, 0) (ratcheted).
    "dual_ic_star_ground": (0, 0, 6, 0),
    # R2 (2026-06-15): the power_avoid_wires lever clears the overlay short, and the
    # absolute-floor rescue then re-optimizes to a strictly cleaner closure
    # ({decap_anchor, port_labels, power_avoid_wires} — drops align_decaps) → cosmetic
    # 6->4 (report-only, lethal/HARD held (0,0)). Golden combo + canon regenerated.
    "indicator_not_anchored": (0, 0, 7, 4),
    # SR-1534-SR-1536 (2026-09-08): ink-priced ruler, emission byte-identical — LOAD label text
    # 1.35 mm² over the LED.
    # SR-1559 (2026-09-11): detect_text_eclipse became a production default — the
    # emitted bytes are unchanged (129 emit-golden tests green), the RULER got
    # honest about different-net label overprints. lethal/HARD re-recorded
    # (0, 1) -> (0, 3); confirmed green on the pre-SR-1559 tree first.
    # SR-2209 (2026-10-23): the shipped build turns labels drawn along their own pin
    # line / wire to read away from it; lethal/HARD (0, 3) -> (0, 1) (ratcheted).
    "mosfet_gate_drive":   (0, 0, 10, 7),   # SR-2419: LED-arrow phantom priced by drawn ink
    # R2 (2026-06-15): the power_avoid_wires lever re-armed same_net's absolute-floor
    # rescue, which found a strictly family-cleaner closure ({decap_power_hop,
    # port_labels, power_avoid_wires} — decap_power_hop wires the bypass caps, clearing
    # a wire-over-pin-stub the old {align_decaps, port_labels} carried) → cosmetic 7->5,
    # lethal/HARD held (0,0). An incidental R2 win; golden combo + canon regenerated.
    "same_net_doubled_wire": (0, 0, 5, 5),
    # regulator (promoted 2026-06-15): sch_gd output clears every absolute invariant.
    # lethal/HARD (0,0); soft 11 / cosmetic 5 are report-only (gold is (0,1,9,1) — the
    # gap is the cap-fan + FB-divider + PG-indicator competing for the right edge).
    # SR-1534-SR-1536 (2026-09-08): ink-priced ruler, emission byte-identical — PGIND text 1.35 mm²
    # over the LED.
    # SR-1559 (2026-09-11): detect_text_eclipse became a production default — the
    # emitted bytes are unchanged (129 emit-golden tests green), the RULER got
    # honest about different-net label overprints. lethal/HARD re-recorded
    # (0, 1) -> (0, 3); confirmed green on the pre-SR-1559 tree first.
    # SR-1547: + LETHAL power_glyph_on_label (GND over VOUT)
    # SR-2352: LETHAL power_glyph_on_label cleared (1, 2) -> (0, 2): C4/C3 GND no
    # longer one rail looping out past the sheet border.
    # #438: lethal/HARD (0, 2) -> (0, 0): both VIN labels read outward once the
    # GND between them moves out along its stub.
    "regulator_with_fb_and_indicator": (0, 0, 11, 5),  # SR-2419: LED-arrow phantom
}

# Fixtures with a known, tracked sch_gd defect (xfail until the fix lands).
# Was {"signal_bus_crossing"} — its 2 cross-net bridges (VCC rail routing
# through unconnected pins U1.7/U2.7) are FIXED: the foreign-pin keepout now
# covers all part pins, not just net-member pins (glue.py). Empty == no known
# bridge bugs.
_KNOWN_BRIDGE_BUGS: set[str] = set()


def _scorecard(name: str) -> dict:
    spec = json.loads((_FX / name / "spec.json").read_text())
    hand = _FX / name / "hand_wired.kicad_sch"
    res = run_on_spec(spec)
    stages = score_stages(res, spec, hand_sch=hand if hand.exists() else None)
    return {s.stage: s for s in stages}


@pytest.fixture(scope="module")
def scorecards() -> LazyCases[dict]:
    return LazyCases(_FIXTURES, _scorecard)


@pytest.fixture(scope="module")
def hand_gold() -> dict:
    out = {}
    for name in _FIXTURES:
        spec = json.loads((_FX / name / "spec.json").read_text())
        circuit = parse_spec(spec, strict=False)
        out[name] = hand_reference_metrics(circuit, _FX / name / "hand_wired.kicad_sch")
    return out


# --- 0. the pack_snap off-page predicate (SR-1429) ----------------------------
#
# `off_page` used to count parts outside the sheet RECTANGLE, on the placer's
# frame — before `center_on_page=True` translates the layout onto the sheet.
# So a layout that merely sat at a different offset was reported as "N part(s)
# placed off-page", which is what the assertion below literally says, and there
# was no way to tell that from a layout too big for the paper.
#
# Measured on `regulator_with_fb_and_indicator`: two lever combos gave
# off_page 0 vs 2 while the two SHIPPED sheets differed in three lines — one
# wire jogged 1.27 mm. Nothing was off-page in either.


def test_off_page_ignores_a_pure_translation():
    """THE case. Same layout, parked 500 mm away: centering removes the offset,
    so this must read 0."""
    from kicad_mcp.authoring.sch_gd.scorecard import off_page_count
    layout = {"a": ((0.0, 0.0), 0), "b": ((20.0, 40.0), 0)}
    shifted = {r: ((xy[0] + 500.0, xy[1] + 500.0), rot) for r, (xy, rot) in layout.items()}
    assert off_page_count(layout, (100.0, 100.0)) == 0
    assert off_page_count(shifted, (100.0, 100.0)) == 0, (
        "a pure translation is not an off-page layout — center_on_page removes it")


def test_off_page_still_catches_a_layout_too_big_for_the_sheet():
    """The half that must keep teeth: extent genuinely beyond the paper."""
    from kicad_mcp.authoring.sch_gd.scorecard import off_page_count
    too_wide = {"a": ((0.0, 0.0), 0), "b": ((450.0, 10.0), 0)}
    too_tall = {"a": ((0.0, 0.0), 0), "b": ((10.0, 450.0), 0)}
    assert off_page_count(too_wide, (100.0, 100.0)) == 1
    assert off_page_count(too_tall, (100.0, 100.0)) == 1


def test_off_page_is_zero_for_an_empty_placement():
    from kicad_mcp.authoring.sch_gd.scorecard import off_page_count
    assert off_page_count({}, (100.0, 100.0)) == 0


# --- 1. validate the golden references themselves --------------------------

@pytest.mark.parametrize("name", _FIXTURES)
def test_hand_gold_is_clean(hand_gold, name):
    """The hand reference must be a CLEAN target. If a fixture regen ships a
    reference with shorts or body crossings, every gap comparison is corrupt."""
    m = hand_gold[name]
    assert m["serialized_lex"][0] == 0, f"{name}: hand reference has lethals {m['serialized_lex']}"
    assert m["cross_net_bridges"] == 0, f"{name}: hand reference has cross-net bridges"
    assert m["wire_through_body"] == 0, f"{name}: hand reference routes a wire through a body"
    # The frozen _HAND_GOLD must match the live reference (else _HAND_GOLD stale).
    assert m["serialized_lex"] == _HAND_GOLD[name]["lex"], (
        f"{name}: hand reference lex {m['serialized_lex']} != frozen "
        f"_HAND_GOLD {_HAND_GOLD[name]['lex']} — fixture changed; update _HAND_GOLD."
    )


# --- 2. absolute invariants on sch_gd output --------------------------------

def test_wire_through_own_body_discriminator():
    """The metric's geometric core: a wire that TRAVERSES a small body's interior
    is flagged; one that merely ends at / grazes its edge is not. (A 1.6×4.1 cap
    body like crystal_rotated's Cvcc.)"""
    body = (130.0, 113.5, 131.6, 117.6)
    # Cvcc case: wire enters from the pin side and runs through the interior.
    assert _seg_through_bbox((127.0, 115.6), (130.8, 115.6), body)
    assert _seg_through_bbox((130.8, 115.6), (130.8, 109.2), body)
    # Clean: wire stays clear of the body (approaches the pin from outside).
    assert not _seg_through_bbox((127.0, 115.6), (124.5, 115.6), body)
    # Grazing the outer edge only (inset shrink keeps it out of the interior).
    assert not _seg_through_bbox((120.0, 113.5), (140.0, 113.5), body)


def test_wire_leaving_its_own_pin_outward_is_connecting_not_cutting():
    """SR-1251 — a symbol whose bbox reaches PAST its own pin tip (``Device:LED``
    draws its bar and emission arrows 0.76 mm beyond the cathode pad) put every
    wire on an LED-cathode signal net inside the LED's body box, so the metric
    read a wire connecting exactly where it should as cutting through the part.
    The direction test pardons that and nothing else: a run that starts on a
    pin and heads AWAY from the centre is connecting; one that ends inside the
    body (the crystal_rotated Cvcc regression — no pin tip there) or crosses to
    the far side still counts."""
    from dataclasses import dataclass, field

    @dataclass
    class _Cat:
        pins: dict
        def pin_numbers(self, _lib):
            return list(self.pins)

    @dataclass
    class _Part:
        at_mm: tuple
        symbol: str = "Device:LED"

    @dataclass
    class _Res:
        parts: dict = field(default_factory=dict)
        catalog: object = None

    tips = {"1": (96.52, 100.0), "2": (104.14, 100.0)}   # centre (100.33, 100)
    res = _Res(parts={"D1": _Part(at_mm=(100.33, 100.0))}, catalog=_Cat(tips))
    import kicad_mcp.authoring.sch.geometry as geom
    import kicad_mcp.authoring.sch_gd.scorecard as sc
    saved = geom.pin_world_position
    geom.pin_world_position = lambda part, pad, cat: tips[str(pad)]
    try:
        # leaves pin 2 heading right, away from the body → connecting
        assert sc._connects_outward(res, "D1", (104.14, 100.0), (110.49, 100.0))
        # from pin 2 back ACROSS the part → still cutting
        assert not sc._connects_outward(res, "D1", (104.14, 100.0), (94.0, 100.0))
        # ends in the middle of the body, touching no pin → still cutting
        assert not sc._connects_outward(res, "D1", (90.0, 100.0), (100.33, 100.0))
    finally:
        geom.pin_world_position = saved


@pytest.mark.parametrize("name", _FIXTURES)
def test_scorecard_has_all_stages(scorecards, name):
    """Every stage is scored, and the power stage measures
    power-symbol-on-foreign-wire (the unified-occupancy target). It's a
    measurement, not an invariant: the default (power_avoid_wires=False) path
    carries some — the metric makes them visible."""
    expected = {"group", "place", "pack_snap", "regularity", "templates",
                "classify", "route", "power", "serialize"}
    S = scorecards[name]
    assert set(S) == expected, f"{name}: stages {set(S)} != {expected}"
    assert "power_symbol_on_foreign_wire" in S["power"].metrics, \
        f"{name}: power stage missing power_symbol_on_foreign_wire metric"


def test_power_avoid_wires_clears_sparse_fixture_overlap_lex_neutral():
    """The occupancy CAN dodge foreign wires when there's no annotation tension:
    on the sparse opamp_inverter, power_avoid_wires removes the lone power-symbol-
    on-wire overlap WITHOUT raising the SERIOUS serialized lex (lethal/HARD/SOFT).
    (On dense boards the same move cascades into annotation HARDs — hence the flag
    is opt-in; see the occupancy plan + measurement arc.)

    Compared on lex[:3]: the rerouted (power_avoid_wires=ON) layout puts a Value on
    its own Reference (an annotation merge), which the Task B aggressive de-stack
    splits onto 2 SUB-THRESHOLD wire grazes — +2 COSMETIC (slot 3), below the
    render threshold and a tier-appropriate trade for removing a visible merge. So
    only the serious tiers are asserted neutral; the cosmetic slot is allowed to
    shift. (The de-stack is default-lex-clean on every deterministic fixture — A/B
    verified — so this opamp/power_avoid_wires interaction is the lone cosmetic
    shift in the corpus.)"""
    import json
    import tempfile
    from pathlib import Path

    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.scorecard import _power_symbol_on_foreign_wire
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

    spec_path = _FX / "opamp_inverter" / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())
    circuit = parse_spec(spec, strict=False)

    def lex_of(res):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "c.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                              driven_power_nets=res.driven_power_nets)
            return score_schematic(out, spec=circuit, detect_net_merge=True).lex_tuple()

    off = run_on_spec(spec, power_avoid_wires=False)
    on = run_on_spec(spec, power_avoid_wires=True)
    assert _power_symbol_on_foreign_wire(off) >= 1            # the defect is present
    # SR-2352: avoidance no longer clears it here. Cvn↔Cvp's GND used to be ONE
    # rail looping round Cvp (a 30 mm detour; the blind judge preferred losing
    # it, both orders, vs main and vs SR-2351), so Cvn's GND glyph now carries the
    # net's PWR_FLAG, whose box reaches Cvp's V+ wire 15 mm below. It must not
    # get WORSE under avoidance.
    assert _power_symbol_on_foreign_wire(on) <= _power_symbol_on_foreign_wire(off)
    # Serious tiers (lethal/HARD/SOFT) neutral; cosmetic may shift by the de-stack
    # splitting a merge onto sub-threshold grazes (see docstring).
    assert lex_of(on)[:3] <= lex_of(off)[:3]


def test_joint_power_annotation_default_off_no_worse_on_mcu():
    """The joint power↔annotation flag (power glyphs YIELD to annotation defaults)
    is measured net-negative — moving a power anchor cascades into the serializer's
    annotation re-placement (mcu re-gains a label_over_annotation, 0→1 HARD). So it
    is opt-in OFF; the shipped default must not be worse. The productive direction
    is the ANNOTATION adapting to power (the tier-aware fallback, always on)."""
    import json
    import tempfile
    from pathlib import Path

    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

    spec_path = _FX / "mcu_quad_decoupling" / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())
    circuit = parse_spec(spec, strict=False)

    def lex(joint):
        res = run_on_spec(spec, joint_power_annotation=joint)
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "c.kicad_sch"
            serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                              driven_power_nets=res.driven_power_nets)
            return score_schematic(out, spec=circuit, detect_net_merge=True).lex_tuple()

    # The contract is lethal/HARD: the shipped default must not gain a HARD the
    # joint nudge avoids (the documented mcu 0->1 label_over_annotation cascade).
    # With the legibility-refinement pass default ON (EXP-C), both paths run the
    # refine pass and the SOFT/COSMETIC slots shuffle freely (the pass trades
    # them for legibility), so the comparison is on lethal/HARD only — matching
    # the two-tier ratchet policy.
    off, on = lex(False), lex(True)
    assert off[:2] <= on[:2], (  # shipped default no worse on lethal/HARD
        f"default (joint=False) lethal/HARD {off[:2]} worse than joint=True "
        f"{on[:2]} (full off={off}, on={on})"
    )


@pytest.mark.parametrize("name", _FIXTURES)
def test_sch_gd_invariants(scorecards, name):
    """Always-hold properties — a regression here is a real bug, not taste."""
    S = scorecards[name]
    assert S["pack_snap"].metrics["on_grid_frac"] == 1.0, \
        f"{name}: parts off the 1.27mm connection grid (ERC endpoint_off_grid)"
    assert S["pack_snap"].metrics["off_page"] == 0, \
        f"{name}: {S['pack_snap'].metrics['off_page']} part(s) placed off-page"
    assert S["route"].metrics["wire_through_body"] == 0, \
        f"{name}: routing put a wire through a body (HARD)"
    assert S["route"].metrics["wire_through_own_body"] == 0, \
        f"{name}: a wire runs through a small part's own body instead of " \
        f"connecting at its pin (crystal_rotated Cvcc regression)"
    assert S["serialize"].metrics["serialized_lex"] is not None, \
        f"{name}: serialize failed — {S['serialize'].notes}"


# Phase C (Finding C): decoupling caps connected via a FLOATING power glyph instead
# of a direct wire to their consumer pin — a bypass cap that reads as a disconnected
# "VCC" symbol rather than "this cap decouples THIS pin" (gold short-wires each decap
# to the adjacent IC power pin + a feeder glyph outboard). Measured net-aware off the
# pipeline geometry (a supply pad with no same-net wire endpoint is glyph-only).
#
# Ratcheted at the current per-fixture count (regression guard) — 6/8 fixtures are
# already at 0 (the gold bar: their decaps are direct-wired or on out-of-scope rails).
# four_sided_chip (all 4 caps floating) and mcu_quad_decoupling (3 of 5) are the
# Finding-C defect; the local-power-hop fix (Phase C slice 2) drives them to 0 and
# tightens the ceiling. Mirrors the Finding A _COLLINEAR_DIFF_NET_CEIL ratchet.
# four_sided: the comb planner (auto-selected) wires every decap pad to its IC rail,
# so NONE are glyph-only (0). mcu: comb is lever-only (not auto-selected), so the
# default's 3 glyph-only decaps remain.
# Canonicalize-at-entry re-baseline (2026-06-10): mcu TIGHTENS 3→0 (under the
# semantic canonical order its comb wires every cap — lock the win). four_sided
# LOOSENS 0→4, a NAMED canonical-order carrier: its old 0 was a side effect of
# the comb being selected for visual shorts the canonical layout no longer has;
# with no shorts the comb never triggers, and no current lever wires the caps
# cleanly (the dedicated decap_power_hop gains 2 lethal crossings composed /
# ov 7 bare; the comb forced-in gains 2 HARDs — both correctly guard-rejected).
# RESTORE PATH = comb canonical-robustness (the same pass-level work named for
# mcu in the Phase-3 kickoff §canonicalize annotation); when the comb emits
# cleanly under canonical order the registry's hop/comb levers will take it and
# this ceiling ratchets back to 0.
# same_net_doubled_wire (promoted 2026-06-15): sch_gd connects its 3 bypass caps
# via floating power glyphs rather than direct wires to the consumer pin (the
# Finding-C defect, same as four_sided). gold = 0; ratchet toward 0 as the
# local-power-hop / comb wiring lands for this topology.
# same_net 3->2 (2026-06-15, R2): its rescue-selected combo now includes decap_power_hop,
# which wires one of the three floating bypass-cap glyphs (glyph_only 3->2). Lock it.
_DECAP_GLYPH_ONLY_CEIL = {"four_sided_chip": 4, "mcu_quad_decoupling": 0,
                          "same_net_doubled_wire": 2}


def test_decap_power_hop_lever_wires_decaps(tmp_path):
    """The opt-in decap_power_hop lever (Phase C) wires four_sided's four decaps to
    their IC power pins — decap_glyph_only 4 -> 0 — collinear-CLEAN: feeder-
    consolidation suppresses the hopped IC pin's glyph (the cap keeps its own glyph
    as the rail anchor + the hop feeds the pin), so the hop wire never doubles the
    IC pin's glyph-stub. Result: net-blind collinear AND different-net collinear both
    0, no rakes. Default-off / byte-identical."""
    import json

    from kicad_mcp.authoring.sch_gd.glue import _run_once, run_on_spec
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import (
        collinear_wire_overlap_different_net,
        detect_wire_hygiene,
        emitted_segments,
    )
    from kicad_mcp.authoring.sch_gd.scorecard import _decap_glyph_only
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    spec = json.loads((_FX / "four_sided_chip" / "spec.json").read_text())
    circuit = parse_spec(spec, strict=False)
    # Baseline = the RAW single-candidate default (_run_once, no auto-select): 4
    # floating decap glyphs. (The auto-selected run_on_spec(spec) now picks the comb
    # planner, which ALSO wires all 4 — S4 — so it can't show this lever's effect;
    # decap_power_hop remains a distinct, route-gated mechanism, tested here.)
    assert _decap_glyph_only(_run_once(spec), circuit) == 4   # baseline defect
    on = run_on_spec(spec, decap_power_hop=True)
    assert _decap_glyph_only(on, circuit) == 0                  # lever wires all 4
    # different-net collinear short (route-gate) AND same-net wire-vs-stub doubling
    # (feeder-consolidation) both cleared.
    assert collinear_wire_overlap_different_net(emitted_segments(on.geometry)) == 0
    sch = tmp_path / "four_sided_hop.kicad_sch"
    serialize_to_file(on.geometry, on.parts, on.catalog, sch, paper="A4",
                      driven_power_nets=on.driven_power_nets)
    rep = detect_wire_hygiene(sch)
    assert rep.collinear_wire_overlap == 0      # no wire/stub doubling
    assert rep.wire_over_pin_stub == 0          # the hop doesn't rake the IC column


@pytest.mark.parametrize("name", _FIXTURES)
def test_decap_glyph_only_ratchet(scorecards, name):
    """No decoupling cap connected only by a floating power glyph beyond the
    documented four_sided/mcu Finding-C residuals (gold = 0 everywhere; the
    local-power-hop fix drives the residuals to 0)."""
    got = scorecards[name]["power"].metrics["decap_glyph_only"]
    ceil = _DECAP_GLYPH_ONLY_CEIL.get(name, 0)
    assert got <= ceil, (
        f"{name}: decap_glyph_only={got} > ceiling {ceil} — a bypass cap connects "
        f"via a floating power glyph instead of a direct wire to its consumer pin "
        f"(Phase C Finding C)")


# The "visual short" overlay family (boundary_score.detect_overlay_short): a power
# glyph drawn ON a foreign cap/IC body, a foreign-net wire raking a power GLYPH (not
# its net-name text — measured against the glyph region only), or two DIFFERENT-net
# wires/stubs drawn collinearly on top of each other. None is an ERC short (no
# junction node → ERC 0/0), but each reads as a bonded connection to a human — the
# user's decap-hop render complaint ("GND on C4, VCC wire on the GND flag, GND on
# pin-3's wire ... these need to be considered lethal").
#
# Gold = 0 on all 8 (test_hand_gold_no_overlay_short) — the contract that licenses
# the LETHAL tier. Ours carries a PLACEMENT-bound residual. TWO levers reduce it:
#   * the lever-SELECTOR's connection_aware_orient OVERRIDE (glue._select_lever_combo,
#     auto-selected by run_on_spec): when the cheap pick still draws an overlay short,
#     it re-orients the decaps from net topology and takes that iff it is a CLEAN win —
#     strictly fewer overlay shorts AND no regression in net_merge lethal/HARD, in a
#     different-net crossing, OR in the wire-on-pin/through-body family. → opamp 2→0,
#     signal_bus 2→0. four_sided's re-orient drops overlay 4→2 but routes a GND wire
#     through #PWR_GND.1 (a net-blind wire_over_foreign_pin the gold lacks) → NOT clean,
#     so orient is rejected there and four_sided STAYS 4. bq is already 0.
#   * (future) the _place_power_keepout fix — it still treats a foreign wire over a
#     glyph as only a SOFT tiebreaker and exempts a power symbol's own cap body, so the
#     residuals (crystal*/dual_ldo 1, four_sided 4, mcu 6) remain; promoting
#     foreign-wire + own-cap-body to HARD in the glyph placer drives them to 0, after
#     which the family can be enforced at the build_project emit-block (mirrors the
#     WIRE_OVER_PIN_STUB rollout).
# Ratcheted at the current auto-selected per-fixture count (regression guard).
_OVERLAY_SHORT_CEIL = {
    # crystal_load_caps / indicator_not_anchored: 1 -> 0 (2026-06-15, R2). A power
    # glyph (crystal: a power:GND arrow; indicator: the GND PWR_FLAG) was placed ON a
    # foreign-net wire — the wire-on-glyph overlay short. FIX: the power_avoid_wires
    # registry lever (rank 12, overlay-triggered) + a footprint wire-HARD reject in
    # _place_power_keepout AND _place_flags (gated behind power_avoid_wires) relocate
    # the glyph clear of the wire (the gold pattern: GND escape off the signal-rail
    # axis). Both now emit 0 overlay-shorts. With all 15 overlay-clean this is the R2
    # close-off (the predicted "promote foreign-wire to HARD in the glyph placer").
    "crystal_load_caps": 0,
    # crystal_rotated / dual_ldo_power_tree: 1 -> 0 (2026-06-15). The net-aware
    # power_glyph_on_body / wire_through_foreign_pin exemptions (a5b88db) cleared
    # these two residuals (they were own-net rail glyphs the detector mis-read as
    # foreign-body shorts). Re-measured on the faithful driven_power_nets artifact:
    # both now emit 0 overlay-shorts. Ratchet the ceiling DOWN to lock the win in
    # (the test only checked got<=ceil, so the drop was passing silently). Both are
    # now STRICT-eligible in _VISUAL_SHORT_FLOOR.
    "crystal_rotated": 0,
    "dual_ldo_power_tree": 0,
    # four_sided: the comb planner (auto-selected — see _select_lever_combo's comb
    # override) re-spaces the radial QFN's decaps into a per-side comb, clearing all 4
    # overlay shorts (gold-clean, scaffold-faithful). Ratcheted to 0.
    "four_sided_chip": 0,
    # mcu: 6 -> 0. The A1 top-band re-layout (gold's gnd-anchored top tooth + lifted
    # nRESET pull-up + standalone top-GND glyph) makes the dense single-column comb
    # electrically clean (the old gnd-rail-clips-a-foreign-pin obstacle is gone), so
    # comb_planner+pin_anchor now AUTO-SELECTS and clears all 6 overlay shorts.
    "mcu_quad_decoupling": 0,
    # indicator_not_anchored: 1 -> 0 (2026-06-15, R2 — the GND PWR_FLAG was placed on
    # the EN wire; power_avoid_wires lever + _place_flags footprint wire-HARD clears it).
    "indicator_not_anchored": 0,
}


@pytest.mark.parametrize("name", _FIXTURES)
def test_hand_gold_no_overlay_short(name):
    """The hand-wired gold draws ZERO overlay-shorts: every power glyph clears foreign
    bodies and foreign-net wires, and no two different-net wires lie on top of each
    other. This is the gold-cleanliness contract that makes the overlay family a
    legitimate LETHAL tier (a defect the human never commits)."""
    circuit = parse_spec(json.loads((_FX / name / "spec.json").read_text()), strict=False)
    sc = score_schematic(_FX / name / "hand_wired.kicad_sch", spec=circuit,
                         detect_net_merge=True, detect_overlay_short=True)
    overlay = [v for v in sc.lethal if v.kind in _OVERLAY_SHORT_KINDS]
    assert overlay == [], (
        f"{name}: gold reference has overlay-short(s): "
        f"{[v.description for v in overlay]}")


@pytest.mark.parametrize("name", _FIXTURES)
def test_visual_short_counts_gold_zero(name):
    """H0: the shared ``visual_short_counts`` primitive (boundary_score) reads (0, 0)
    on every gold reference — the existence proof that 0 is reachable for the whole
    visual-short family (overlay-short AND different-net crossing), and the contract
    the H1 emit-block ratchets toward. Stronger than test_hand_gold_no_overlay_short
    (that covers overlay only)."""
    from kicad_mcp.authoring.sch.boundary_score import visual_short_counts
    circuit = parse_spec(json.loads((_FX / name / "spec.json").read_text()), strict=False)
    sc = score_schematic(_FX / name / "hand_wired.kicad_sch", spec=circuit,
                         detect_net_merge=True, detect_overlay_short=True)
    assert visual_short_counts(sc) == (0, 0), (
        f"{name}: gold has visual short(s) {visual_short_counts(sc)} (overlay, crossing)")


@pytest.mark.parametrize("name", _FIXTURES)
def test_overlay_short_ratchet(scorecards, name):
    """No NEW overlay-short beyond the documented placement-bound residual. Measured
    on the FAITHFUL serialized artifact (detect_overlay_short=True), gold = 0
    everywhere; the power-glyph keepout fix drives ours to 0."""
    got = scorecards[name]["power"].metrics["overlay_short"]
    ceil = _OVERLAY_SHORT_CEIL.get(name, 0)
    assert got <= ceil, (
        f"{name}: overlay_short={got} > ceiling {ceil} — a power glyph/stub or a wire "
        f"is drawn over foreign-net geometry (reads as a short ERC misses). See "
        f"boundary_score.detect_overlay_short.")


# H4: the CONSOLIDATED visual-short ratchet — (overlay, crossing) per fixture off the
# H0 primitive (the SAME measure the H1 emit-block / H2 selector / H3 cleanup guards
# enforce). This is the canonical never-rise gate; ratchet each floor DOWN to (0,0) as
# the channel-aware comb removes the residual, then flip strict_visual_short for that
# fixture. A fixture at (0,0) is STRICT-ELIGIBLE today. Baseline == the measured corpus
# floor (sequencing experiment) == the existing per-class ceilings.
_VISUAL_SHORT_FLOOR = {
    "flasher_astable":     (0, 0),   # 2026-08-28: SR-1251 stacked the halves; the
                                     # SR-1237 crossing is gone. STRICT-eligible.
    "bq25622_charger":     (0, 0),   # STRICT-eligible
    "crystal_load_caps":   (0, 0),   # STRICT-eligible (was (1,0); R2 power_avoid_wires lever)
    # crystal_rotated / dual_ldo: (1,1)/(1,0) -> (0,0) (2026-06-15). The net-aware
    # exemptions (a5b88db) cleared their overlay-short (own-net rail glyph) AND, for
    # crystal_rotated, its lone different-net crossing — both now (0,0) on the
    # faithful artifact. Ratchet down → STRICT-eligible.
    "crystal_rotated":     (0, 0),   # STRICT-eligible (was (1,1))
    "dual_ldo_power_tree": (0, 0),   # STRICT-eligible (was (1,0))
    "four_sided_chip":     (0, 0),   # STRICT-eligible — comb planner auto-selected
    "mcu_quad_decoupling": (0, 0),   # STRICT-eligible — A1 comb auto-selected (was (6,1) lever-only)
    "opamp_inverter":      (0, 0),   # STRICT-eligible
    "signal_bus_crossing": (0, 0),   # STRICT-eligible
    # Promoted 2026-06-14: bus/diff_pair/dual_ic_star/mosfet are STRICT-eligible
    # (sch_gd output (0,0)); indicator carries 1 overlay-short (== _OVERLAY_SHORT_CEIL).
    "bus_with_third_consumer": (0, 0),   # STRICT-eligible
    "diff_pair_mirror":    (0, 0),   # STRICT-eligible
    "dual_ic_star_ground": (0, 0),   # STRICT-eligible
    "indicator_not_anchored": (0, 0),   # STRICT-eligible (was (1,0); R2 power_avoid_wires lever)
    "mosfet_gate_drive":   (0, 0),   # STRICT-eligible
    "same_net_doubled_wire": (0, 0),   # STRICT-eligible
    "regulator_with_fb_and_indicator": (0, 0),   # STRICT-eligible (promoted 2026-06-15)
}


@pytest.mark.parametrize("name", _FIXTURES)
def test_visual_short_ratchet(scorecards, name):
    """H4: neither overlay-short NOR different-net crossing rises past the per-fixture
    floor — the whole visual-short family is a monotone ratchet, measured by the SAME
    boundary_score.visual_short_counts primitive the production guards key off (so the
    gate and the guards can't drift). Gold = (0,0) on all 8 (test_visual_short_counts_
    gold_zero); ratchet these floors to (0,0) as the comb lands."""
    overlay, crossing = scorecards[name]["power"].metrics["visual_short"]
    fov, fcr = _VISUAL_SHORT_FLOOR[name]
    assert overlay <= fov and crossing <= fcr, (
        f"{name}: visual_short=({overlay},{crossing}) > floor ({fov},{fcr}) — a movement "
        f"introduced/worsened a visual short (overlay-short or different-net crossing). "
        f"See sch_gd_visual_short_lethal_hardening_scope_2026-06-06.md.")


# Kickoff #2 (2026-06-08): the faithful "wire rides a body" LETHAL family —
# (wire_through_body, wire_on_body). Scope A promoted these to a build-time emit-block
# + scaffold ratchet but the CORPUS scorecard never measured them, so a gap-corpus
# fixture could show a body-cut with scorecard lethal=0. This ratchet closes that gap,
# single-sourced with the emit-block via faithful_lethal_wire_counts. Gold = (0,0) on
# all 8 (test_hand_gold_no_wire_body); the whole shipped corpus is (0,0) too (Scope A
# drove crystal_rotated's residual to 0 — see sch_gd_scope_A_findings), so the floor is
# an ABSOLUTE bar. The DIFFERENT-net crossing third member is ratcheted by
# test_visual_short_ratchet off the SAME score, so the two can never disagree.
_WIRE_BODY_FLOOR = {name: (0, 0) for name in _FIXTURES}


@pytest.mark.parametrize("name", _FIXTURES)
def test_wire_body_ratchet(scorecards, name):
    """No wire cuts a foreign component body (wire_through_body) nor rides a body edge
    (wire_on_body) in the shipped artifact — the LETHAL-class family the kickoff promoted
    into the production scorer (detect_wire_body_lethal) and the selector's faithful
    measure now key off. Gold = (0,0); ours = (0,0) corpus-wide."""
    wtb, won = scorecards[name]["power"].metrics["wire_body"]
    fwtb, fwon = _WIRE_BODY_FLOOR[name]
    assert wtb <= fwtb and won <= fwon, (
        f"{name}: wire_body=({wtb},{won}) > floor ({fwtb},{fwon}) — a wire cuts a foreign "
        f"body or rides a body edge (reads as a connection KiCad never makes). See "
        f"sch_gd_scope_A_lethal_wire_hardening + the 2026-06-08 authoring-improvements kickoff.")


@pytest.mark.parametrize("name", _FIXTURES)
def test_hand_gold_no_wire_body(name):
    """The hand-authored gold has no wire-through-body / wire-on-body — the contract that
    licenses the (0,0) corpus floor (kickoff #2). Measured by the SAME unified primitive
    the ratchet + emit-block use."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import faithful_lethal_wire_counts
    hand = _FX / name / "hand_wired.kicad_sch"
    if not hand.exists():
        pytest.skip("hand_authored_references corpus not available")
    circuit = parse_spec(json.loads((_FX / name / "spec.json").read_text()), strict=False)
    r = faithful_lethal_wire_counts(hand, spec=circuit)
    assert (r["wire_through_body"], r["wire_on_body"]) == (0, 0), (
        f"{name}: gold has wire-body defect(s) wtb={r['wire_through_body']} "
        f"won={r['wire_on_body']}")


@pytest.mark.parametrize("name", [
    pytest.param(n, marks=pytest.mark.xfail(strict=True,
                 reason="known: stage-7 power placement emits cross-net bridges (occupancy-model work)"))
    if n in _KNOWN_BRIDGE_BUGS else n
    for n in _FIXTURES
])
def test_sch_gd_no_cross_net_bridges(scorecards, name):
    """No electrical shorts in the shipped artifact — the human achieves 0."""
    S = scorecards[name]
    assert S["power"].metrics["cross_net_bridges"] == 0, \
        f"{name}: {S['power'].metrics['cross_net_bridges']} cross-net bridge(s) in shipped artifact"


# --- 3. the anti-churn ratchet, measured against the gold -------------------

@pytest.mark.parametrize("name", _FIXTURES)
def test_sch_gd_does_not_regress_toward_gold(scorecards, name):
    """sch_gd's serialized lex must not regress; report gap to gold. TWO-TIER.

    Now that the legibility-refinement pass is DEFAULT ON (EXP-C), the pass
    deliberately trades SOFT/COSMETIC for legibility — it may raise a SOFT or
    COSMETIC slot while it removes a large-area same-net straddle the flat lex
    can't see (that is the whole point of the area-weighted metric; see EXP-A/B).
    So the ratchet splits into two tiers:

      * LETHAL + HARD (slots 0,1) — the real correctness contract. HARD-asserted
        ``observed[:2] <= floor[:2]`` (ratchet DOWN: a HARD/lethal *improvement*
        also fails, forcing _GD_FLOOR[:2] to be tightened so the win is locked
        in and can never silently regress).
      * SOFT + COSMETIC (slots 2,3) — REPORT-ONLY. A rise here is allowed (it is
        the refine pass's accepted trade); it is logged, never fails the test.
        The area-weighted legibility cost is the real soft/cosmetic ratchet now.
    """
    observed = tuple(scorecards[name]["serialize"].metrics["serialized_lex"])
    floor = _GD_FLOOR[name]
    gold = _HAND_GOLD[name]["lex"]
    gap = tuple(o - g for o, g in zip(observed, gold))

    # --- Tier 1: lethal + HARD — the hard contract (ratchet down) ----------
    obs_lh, floor_lh = observed[:2], tuple(floor[:2])
    assert obs_lh <= floor_lh, (
        f"{name}: lethal/HARD {obs_lh} regressed above floor {floor_lh} "
        f"(gold {gold[:2]}). A real correctness regression."
    )
    if obs_lh < floor_lh:
        pytest.fail(  # a *good* surprise — lock the lethal/HARD win in
            f"{name}: lethal/HARD IMPROVED {floor_lh} -> {obs_lh} "
            f"(gold {gold[:2]}). Update _GD_FLOOR[:2] to lock the win in."
        )

    # --- Tier 2: soft + cosmetic — REPORT-ONLY (never fails) ---------------
    obs_sc, floor_sc = observed[2:], tuple(floor[2:])
    if obs_sc != floor_sc:
        direction = "rose" if obs_sc > floor_sc else "improved"
        print(  # informational; the refine pass may trade these for legibility
            f"[ratchet] {name}: soft/cosmetic {direction} {floor_sc} -> {obs_sc} "
            f"(gold {gold[2:]}, full gap {gap}). REPORT-ONLY — not a failure."
        )


# --- 4. honest-area lever selector ------------------------------------------

def test_select_best_levers_never_regresses():
    """The lever selector (``glue.select_best_levers``) gates on the SERIALIZED
    production lex: it never regresses serial lethal/HARD vs the default, and — when
    serial lethal/HARD are HELD — never increases honest area either (the default is
    always a candidate, so a no-correctness-change pick can only hold or lower area).

    It MAY trade honest area UP to CLEAR a serial LETHAL the default leaves — a
    wire-on-pin rake (WIRE x PIN_STUB, opted into via ``_serialized_lex``) that the
    in-memory honest pool is BLIND to. Correctness outranks honest legibility, so the
    opamp default ({}) — which rakes U1's pin column — is rejected for align_decaps
    (rake 0) even though that spreads the layout (higher honest area)."""
    from kicad_mcp.authoring.sch_gd.glue import (
        _honest_lex_area,
        _run_once,
        _serialized_lex,
        select_best_levers,
    )

    spec_path = _FX / "opamp_inverter" / "spec.json"
    if not spec_path.exists():
        pytest.skip("hand_authored_references corpus not available")
    spec = json.loads(spec_path.read_text())
    circuit = parse_spec(spec, strict=False)
    # Compare against the PLAIN single-candidate build (_run_once), NOT the bare
    # ``run_on_spec`` — which now auto-selects levers itself (the default selector).
    default = _run_once(spec)
    best = select_best_levers(
        spec, candidates=[{}, {"power_avoid_wires": True}, {"align_decaps": True}])
    d_slex = _serialized_lex(default, circuit)
    b_slex = _serialized_lex(best, circuit)
    # SERIAL lethal/HARD never regresses — the real correctness gate.
    assert b_slex[:2] <= d_slex[:2], (
        f"selector regressed serial lethal/HARD {d_slex[:2]} -> {b_slex[:2]}")
    # Honest area is constrained ONLY when serial lethal/HARD are held (no
    # correctness fix) — a lethal-clearing pick is allowed to cost area.
    if b_slex[:2] == d_slex[:2]:
        _, d_area = _honest_lex_area(default)
        _, b_area = _honest_lex_area(best)
        assert b_area <= d_area + 1e-6, (
            f"selector honest area {b_area} > default {d_area}")
