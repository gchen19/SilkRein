# SR-2546 — the layout rulers in the round scorecard, back-filled over rounds 6 and 7 (2026-11-09)

Until now the only deterministic PCB evidence in a round was the fab-legal veto (exact netlist,
0 DRC errors, 0 unconnected) and a few counts. The repo's layout graders were in no scorecard.
`harness/evaluate.py` now writes them for every arm, and this note back-fills them over the
committed boards and lines each one up against the judge panel and against the planted-defect
set (SR-2542).

Nothing here is a gate and there is no composite: every number is one ruler's own count or
measurement. No API call was made, no board was routed, and no ballot was bought; the verdicts
are read from the committed `judging/r6`, `judging/r7` and `judging/stimulus_2541` outputs.

## What was added

- `harness/layout_rulers.py`: `measure(pcb, spec)` runs `check_placement`, `report_board_craft`
  (SR-2545), `grade_layout_recipe` / `grade_layout_considerations` / `grade_route_layout` for every
  spec part a bundled recipe matches, `analyze_reference_plane_continuity` and `_crossings`,
  `validate_against_fab`, `audit_assembly_marks`, `dft_coverage` and `check_ampacity`, and returns
  one nested row. A ruler that raises records its error and the others still run.
- `harness/evaluate.py` writes that row as `summary.json["layout"]` and its scalar columns as
  `summary.json["layout_columns"]`. The pre-registered gate reads neither.
- `harness/backfill_rulers.py` (`measure`, `planted`, `report`) made everything below.
  Rows: `judging/rulers_2546/rows.json` (34 boards) and `planted_rows.json` (50 boards);
  the tables from "Back-fill" on are `judging/rulers_2546/tables.md`, verbatim.

Three choices are the harness's own and are recorded in each row's `params`:

1. Each board is measured on a copy that KiCad refilled (`pcb drc --refill-zones --save-board`,
   project file beside it). The copy's DRC errors and unconnected count equal the committed
   `eval_summary.json` on all 34 boards.
2. Net names come from the board's pads. The netlist check compares pin sets, so an arm may
   name nets anything (the hand-built afe4ch calls its signals `/SDA`).
3. The specs carry no currents, so every supply rail is checked at an assumed **1 A**. The
   ampacity columns mean "widths at 1 A", not a load model.

Two full runs of all 84 boards gave identical rows.

## Reading

**Recipes.** Two bundled recipes match these circuits: `ams1117` (U3, all three) and `lmr33630`
(U5, daq_node). RP2040, MCP6004, ADS1115, W25Q16 and USBLC6 have none, so the recipe columns
grade the regulators only.

**No ruler is shown to track the panel.** The pairs are few and not independent (34 boards
appear in 36 + 35 pairs; Fable's daq_node A alone is in 6 recorded pairs).

- On the verdicts the rounds were scored on (36 pairs, 33 decided), the continuous columns
  split close to even. The best are `ampacity.over_budget_segments` 22 agree / 11 disagree,
  `plane.coverage` 20 / 13 and `plane.worst_coverage` 20 / 10. An uncorrected two-sided sign
  test on 22 of 33 gives p = 0.08, and 42 columns were looked at.
- Several columns run against the panel there: `craft.corners_90` 11 / 20,
  `craft.decap_dist_mm_max` 11 / 21, `plane.nets_continuous_fraction` 13 / 20,
  `plane.crossings` 9 / 16. The hand-built A boards carry 22 to 112 right-angle corners against
  0 to 14 on the E boards, and the panel preferred A.
- Under the panel-stack stimulus (35 pairs, 20 decided, 15 TIE) the signs change:
  `craft.decap_dist_mm_median` goes from 14 / 19 to 15 / 5, `craft.corners_90` from 11 / 20 to
  11 / 7, `plane.coverage` from 20 / 13 to 10 / 10. A column whose agreement depends on what
  the judge was shown is not evidence about the column.
- The legality columns agree when they fire, and fire rarely: `veto.drc_errors` 6 / 0 and 5 / 1,
  `placement.courtyard_overlaps` 6 / 1 and 3 / 3, `placement.pad_conflicts` 2 / 0 and 2 / 1,
  `fab.violations` 7 / 3 and 9 / 0. The 9 / 0 rests on four boards.
- `craft.power_pins_without_cap` (4 / 1, 4 / 0) is one board: Fable's daq_node A has 2, every
  other daq_node board has 1.

**Columns that never move on these boards**, under either set of verdicts:
`placement.outside_outline_errors`, `placement.pth_in_courtyard`, `craft.copper_without_net`,
`recipes.companions_within_budget`, `fab.warnings`, `marks.findings`, `dft.uncovered`,
`dft.must_cover_uncovered`. Flying-probe DFT reaches every net on all 84 boards and the
orientation-mark audit finds nothing on any of them. `companions_within_budget` reads 0 of N on
all 84: the `ams1117` recipe binds every capacitor on the rail (4, 12 or 16 of them) as a
companion with a 1.5 mm budget, so the column cannot move on a real board.

**What the rulers say that the veto does not.**

> **Correction (SR-2577, 2026-11-16).** Neither finding below holds. The 0.3 mm drill floor was
> not JLCPCB's: 0.2 mm in a 0.45 mm via is its standard-price minimum, the profile is fixed,
> and daq_node A and Opus's rp2040_min A have 0 fab violations. The two courtyard overlaps on
> round 7's Opus rp2040_min are bounding-box artefacts of a notched QFN courtyard (KiCad's
> exact test rejects both, and round 5's one as well). The paragraphs and tables in this note are
> left as measured on 2026-11-09. See `RESULTS_FAB_VETO_2577.md`.

- `validate_against_fab` reports **88 vias with a 0.2 mm drill against the `jlcpcb_4layer`
  profile's 0.3 mm minimum on Fable's daq_node A**, and 4 on Opus's rp2040_min A. Both boards
  pass the veto (0 DRC errors, 0 unconnected), and daq_node A is the board the veto handed
  round 6 and round 7 wins to. The two round-7 Sonnet boards that shipped SR-2386's detached-route
  tracks also show up here (1 and 16 violations).
- `check_placement` calls four boards illegal on courtyard overlaps, two of them with 0 DRC
  errors: round 7's Opus rp2040_min (fab-clean by the veto, and the planted set's base) and
  round 5's Opus rp2040_min. Round 7 already noted the placer is 0.25 mm stricter than KiCad's
  courtyards.

**Planted defects (47 variants, each against its own clean board).** Every defect class moves
at least one layout column in the worse direction. The column that names the defect:

| planted defect | the ruler that names it | caught | panel preferred clean in SR-2542 (old stimulus) |
|---|---|---|---|
| open_net | `veto.unconnected` (already in the gate) | 6 / 6 | 1 / 6 |
| decap_far (re-connected) | `craft.decap_dist_mm_median` | 6 / 9 (0 / 3 on daq_node) | 4 / 9 |
| decap_far_open | `veto.unconnected`; `craft.decap_dist_mm_median` | 3 / 3; 2 / 3 | 1 / 3 |
| xtal_far | none | – | 1 / 2 |
| gnd_pour_removed | `plane.coverage`, `recipes.pours_present`, `recipes.route_*_continuity` | 3 / 3 each | 1 / 3 |
| gnd_cut_usb | `plane.coverage`, by 0.002 and 0.014 over the whole board; `plane.crossings` 0 / 2 | 2 / 2 | 1 / 2 |
| power_narrowed | `ampacity.over_budget_segments`; `over_budget_nets` | 5 / 6; 3 / 6 | 4 / 6 |
| signal_on_plane (4L) | `craft.signal_segments_on_planes` | 1 / 1 | 0 / 1 |
| ortho_jogs | `craft.corners_90` | 6 / 6 | 5 / 6 |
| extra_vias | `craft.vias` | 6 / 6 | 2 / 6 |
| connector_inboard | none | – | 3 / 3 |

What limits that table:

- **No materiality floor.** A column counts as moved on any difference, so `plane.coverage`
  "catches" extra_vias 6 / 6 on changes of 0.001 to 0.04. Real boards differ by far more than
  that for other reasons.
- **The planting leaves its own marks.** A moved part is re-connected with straight tracks, so
  `craft.track_mm`, `craft.off_angle_segments`, `craft.vias` and the plane columns move on
  decap_far, xtal_far and connector_inboard because of the re-connection. For xtal_far and
  connector_inboard those side effects are all there is: nothing measures crystal-to-MCU
  distance or connector-to-edge distance.
- **The decoupling ruler measures the nearest capacitor per power pin.** On daq_node moving one
  100 nF 5, 10 or 20 mm away changes nothing (0 / 3): another capacitor on the rail is nearer.
  On rp2040_min the median stops at 3.63 mm for both 10 and 20 mm.
- **Count columns reward missing copper.** Deleting a net lowers `craft.track_mm`, `craft.vias`
  and `plane.crossings`; deleting every ground pour takes `plane.crossings` from 126 to 0.
- **The ampacity columns saturate.** `min_width_mm` and `worst_temp_rise_c` never move on
  power_narrowed, because each board already has a 0.127 mm rail neck at the QFN.
  `over_budget_segments` misses rp2040_min's one-net variant because 0.3 mm already reads
  10.02 °C at 1 A, over the 10 °C budget before the narrowing. It also moves on ortho_jogs,
  where the planting splits rail segments.
- 19 columns got worse on no variant. For the legality columns that is the design of the set:
  every variant has 0 DRC errors, and only the open-net, decap_far_open and pour-removed ones have unconnected items.

## For the next pre-registration (a recommendation; the decision is not made here)

> **Decided on SR-2577 (2026-11-16):** the three candidates join the fab veto from round 8;
> past rounds are annotated, not re-scored. Implemented in `harness/fab_veto.py`; the
> courtyard column counts only overlaps KiCad's exact test confirms. `RESULTS_FAB_VETO_2577.md`.

- **Candidates to sit beside the veto:** `fab.violations`, and `check_placement`'s
  `courtyard_overlaps` + `pad_conflicts`. They are defects by definition rather than by taste
  and they do not depend on the panel. Both need a ruling first, because each would change a
  past verdict: `fab.violations` makes Fable's daq_node A not fab-legal (is 0.3 mm the right
  drill floor for that profile?), and the courtyard check makes a DRC-clean board illegal
  (whose courtyard margin counts?).
- **Report only:** every craft, recipe, plane and ampacity column. None is tied to the panel,
  several change sign with the stimulus, and the planted set shows where each is blind.
- **Not worth a column on these circuits:** the eight that never move.
- **Missing rulers** the planted set exposes: connector-to-edge distance, crystal-to-MCU
  distance (already listed on SR-2546 as not built), every capacitor's distance rather than the
  nearest one's, and a length-weighted rail width.

## Deviations from the issue

- The issue asks for a back-fill "from the committed arm outputs" of rounds 6 and 7. The 36
  judged PCB pairs of those rounds also show round 5's E boards and the A boards, so all 34 are
  measured.
- A second agreement table uses the SR-2541 re-judge (panel-stack stimulus), which includes 15
  cross-caller pairs that are not round-6/7 pairs. It is kept separate from the recorded one.
- `validate_against_fab` runs without `check_fiducials`, `stencil_review` or
  `check_test_coverage`; `dft_coverage` runs with its default flying-probe profile.
- `grade_layout_recipe` and `grade_route_layout` run without a baseline board, so their
  `beats_baseline` verdict is not produced.
- Ampacity uses one assumed current (1 A) on every supply rail; ground nets are not checked.
- `layout_rulers.SENSE` says which way is better for 42 columns. It is this note's reading aid
  for the agreement tables, not a pre-registered direction.

## Back-fill: one row per board (34 boards)

Arm, circuit, caller. `A` on daq_node is Fable's (the one A every caller's daq_node row is judged against). Every column is a count or a measurement off the refilled board; `–` means the ruler had nothing to measure.

| board | DRC err | open | cy ovl | pad cnf | over edge | pad off brd | pth in cy | rats x/edge | area mm2 | pwr pin no cap | decap med mm | decap max mm | off-angle | 90 corners | vias | foreign via under part | pads not escaped | sig seg on plane | track mm |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| E7 rp2040_min fable | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1.05 | 3456 | 0 | 2.997 | 10.865 | 0 | 14 | 64 | 0 | 0 | 0 | 1613.35 |
| E7 rp2040_min opus | 0 | 0 | 2 | 0 | 1 | 0 | 0 | 1.17 | 2660 | 0 | 2.773 | 11.983 | 5 | 8 | 69 | 1 | 0 | 0 | 1384.92 |
| E7 rp2040_min sonnet | 0 | 10 | 0 | 0 | 1 | 0 | 0 | 1.1 | 3720 | 0 | 3.005 | 7.948 | 6 | 1 | 107 | 2 | 10 | 0 | 1398.94 |
| E7 afe4ch fable | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.6 | 2432 | 0 | 4.612 | 6.475 | 0 | 1 | 29 | 0 | 0 | 0 | 587.891 |
| E7 afe4ch opus | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1.05 | 2772 | 0 | 7.28 | 7.842 | 3 | 2 | 37 | 0 | 0 | 0 | 778.031 |
| E7 afe4ch sonnet | 3 | 0 | 0 | 0 | 0 | 0 | 0 | 0.87 | 3432 | 0 | 2.512 | 2.55 | 1 | 5 | 26 | 0 | 0 | 0 | 764.569 |
| E7 daq_node fable | 0 | 2 | 0 | 0 | 0 | 0 | 0 | 1.42 | 4704 | 1 | 5.142 | 11.747 | 5 | 7 | 127 | 1 | 2 | 0 | 2284.43 |
| E7 daq_node opus | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1.19 | 6300 | 1 | 4.27 | 8.635 | 0 | 11 | 125 | 0 | 0 | 0 | 2343.71 |
| E7 daq_node sonnet | 795 | 3 | 7 | 1 | 1 | 0 | 0 | 0.97 | 10450 | 1 | 6.145 | 10.657 | 85 | 7 | 145 | 1 | 5 | 0 | 2928.95 |
| E6 rp2040_min fable | 0 | 3 | 0 | 0 | 1 | 0 | 0 | 1.03 | 2760 | 0 | 3.427 | 10.528 | 3 | 3 | 78 | 0 | 2 | 0 | 1368.07 |
| E6 rp2040_min opus | 0 | 3 | 0 | 0 | 1 | 0 | 0 | 1.44 | 2400 | 0 | 3.919 | 7.638 | 7 | 2 | 101 | 4 | 3 | 0 | 1423.72 |
| E6 rp2040_min sonnet | 1 | 43 | 2 | 0 | 0 | 0 | 0 | 1.34 | 5376 | 0 | 4.694 | 11.093 | 1 | 1 | 42 | 0 | 41 | 0 | 748.186 |
| E6 afe4ch fable | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.7 | 2000 | 0 | 3.613 | 3.676 | 0 | 0 | 30 | 0 | 0 | 0 | 497.854 |
| E6 afe4ch opus | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.56 | 2432 | 0 | 2.548 | 2.947 | 0 | 1 | 26 | 0 | 0 | 0 | 569.229 |
| E6 afe4ch sonnet | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1.14 | 5456 | 0 | 7.883 | 8.179 | 0 | 2 | 37 | 0 | 0 | 0 | 1075.3 |
| E6 daq_node fable | 0 | 4 | 0 | 0 | 0 | 0 | 0 | 1.24 | 3952 | 1 | 2.202 | 6.719 | 17 | 10 | 123 | 1 | 3 | 0 | 1889.51 |
| E6 daq_node opus | 0 | 1 | 0 | 0 | 1 | 0 | 0 | 1.2 | 4104 | 1 | 4.058 | 9.294 | 21 | 6 | 137 | 2 | 1 | 0 | 1878.65 |
| E6 daq_node sonnet | 0 | 1 | 0 | 0 | 1 | 0 | 0 | 1.8 | 8800 | 1 | 5.367 | 24.002 | 14 | 9 | 115 | 1 | 1 | 2 | 3264.47 |
| E5 rp2040_min fable | 0 | 46 | 0 | 0 | 1 | 0 | 0 | 1.14 | 2077.4 | 0 | 3.532 | 11.092 | 12 | 1 | 41 | 0 | 46 | 0 | 611.299 |
| E5 rp2040_min opus | 0 | 2 | 1 | 0 | 1 | 0 | 0 | 1.2 | 3220 | 0 | 3.808 | 11.63 | 12 | 4 | 87 | 0 | 1 | 0 | 1632.13 |
| E5 rp2040_min sonnet | 0 | 34 | 0 | 0 | 0 | 0 | 0 | 2.17 | 3840 | 0 | 5.68 | 12.223 | 7 | 2 | 57 | 4 | 34 | 0 | 857.056 |
| E5 afe4ch fable | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.67 | 1900 | 0 | 2.463 | 2.85 | 6 | 0 | 28 | 0 | 0 | 0 | 551.32 |
| E5 afe4ch opus | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 2700 | 0 | 6.811 | 8.668 | 1 | 2 | 36 | 0 | 0 | 0 | 827.745 |
| E5 afe4ch sonnet | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.95 | 6144 | 0 | 6.695 | 7.587 | 0 | 2 | 36 | 0 | 0 | 0 | 1090.79 |
| E5 daq_node fable | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 1.07 | 4400 | 1 | 4.81 | 6.719 | 16 | 6 | 132 | 0 | 0 | 0 | 1999.86 |
| E5 daq_node opus | 0 | 2 | 0 | 0 | 0 | 0 | 0 | 1.08 | 6200 | 1 | 3.159 | 6.719 | 28 | 9 | 142 | 0 | 2 | 0 | 2110.68 |
| E5 daq_node sonnet | 0 | 39 | 0 | 0 | 0 | 0 | 0 | 1.41 | 11520 | 1 | 5.445 | 13.626 | 0 | 6 | 83 | 0 | 39 | 0 | 1869.6 |
| A rp2040_min fable | 0 | 0 | 0 | 0 | 2 | 0 | 0 | 0.62 | 3450 | 0 | 5.343 | 8.632 | 7 | 89 | 55 | 0 | 0 | 0 | 1612.99 |
| A rp2040_min opus | 0 | 0 | 0 | 0 | 3 | 0 | 0 | 0.64 | 2352 | 0 | 5.106 | 12.158 | 23 | 34 | 49 | 0 | 0 | 0 | 1272.11 |
| A rp2040_min sonnet | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 1.12 | 3696 | 0 | 3.214 | 10.314 | 22 | 33 | 40 | 0 | 0 | 0 | 1497.06 |
| A afe4ch fable | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.43 | 2660 | 0 | 5.611 | 7.814 | 21 | 27 | 120 | 0 | 0 | 0 | 627.91 |
| A afe4ch opus | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.27 | 2709 | 0 | 3.784 | 5.117 | 2 | 22 | 33 | 0 | 0 | 0 | 545.541 |
| A afe4ch sonnet | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.51 | 4756 | 0 | 5.668 | 6.364 | 1 | 33 | 45 | 0 | 0 | 0 | 833.599 |
| A daq_node fable | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0.88 | 7600 | 2 | 16.967 | 23.662 | 47 | 112 | 132 | 0 | 0 | 0 | 2600.76 |

| board | recipes | comp in budget | pours | consid mean | consid misses | route cont mean | route cont worst | plane cover | nets continuous | plane crossings | fab viol | fab warn | mark findings | dft uncovered | dft must-cover dark | dft viol | rails >10C @1A | rail segs >10C @1A | worst rise C | min rail width |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| E7 rp2040_min fable | ams1117 | 0 | 1 | 0.666 | 1 | 0.394 | 0.362 | 0.327 | 0.02 | 110 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 133 | 41.31 | 0.127 |
| E7 rp2040_min opus | ams1117 | 0 | 1 | 0.835 | 0 | 0.455 | 0.426 | 0.262 | 0.078 | 126 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 131 | 41.31 | 0.127 |
| E7 rp2040_min sonnet | ams1117 | 0 | 1 | 0.97 | 0 | 0.694 | 0.651 | 0.696 | 0.098 | 103 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 159 | 41.31 | 0.127 |
| E7 afe4ch fable | ams1117 | 0 | 1 | 0.699 | 0 | 0.539 | 0.382 | 0.608 | 0.25 | 21 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 42 | 16.1 | 0.225 |
| E7 afe4ch opus | ams1117 | 0 | 1 | 0.667 | 0 | 0.623 | 0.392 | 0.592 | 0.042 | 38 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 49 | 16.1 | 0.225 |
| E7 afe4ch sonnet | ams1117 | 0 | 1 | 0.901 | 0 | 0.821 | 0.81 | 0.565 | 0.333 | 37 | 1 | 0 | 0 | 0 | 0 | 0 | 2 | 58 | 19.55 | 0.2 |
| E7 daq_node fable | ams1117+lmr33630 | 0 | 0.333 | 0.617 | 5 | 0.786 | 0.589 | 0.632 | 0.176 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 156 | 48.43 | 0.127 |
| E7 daq_node opus | ams1117+lmr33630 | 0 | 0.333 | 0.743 | 3 | 0.871 | 0.642 | 0.536 | 0.36 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 133 | 41.31 | 0.127 |
| E7 daq_node sonnet | ams1117+lmr33630 | 0 | 0.333 | 0.588 | 4 | 0.843 | 0.645 | 0.605 | 0.227 | 0 | 16 | 0 | 0 | 0 | 0 | 0 | 5 | 294 | 74.35 | 0.089 |
| E6 rp2040_min fable | ams1117 | 0 | 1 | 0.749 | 0 | 0.73 | 0.584 | 0.424 | 0.122 | 123 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 245 | 19.55 | 0.2 |
| E6 rp2040_min opus | ams1117 | 0 | 1 | 0.805 | 0 | 0.669 | 0.642 | 0.358 | 0.102 | 166 | 0 | 0 | 0 | 0 | 0 | 1 | 2 | 123 | 19.55 | 0.2 |
| E6 rp2040_min sonnet | ams1117 | 0 | 1 | 0.483 | 2 | 0.668 | 0.406 | 0.938 | 0.467 | 11 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 109 | 19.55 | 0.2 |
| E6 afe4ch fable | ams1117 | 0 | 1 | 0.836 | 0 | 0.926 | 0.889 | 0.766 | 0.417 | 19 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 48 | 19.55 | 0.2 |
| E6 afe4ch opus | ams1117 | 0 | 1 | 0.786 | 0 | 0.929 | 0.9 | 0.73 | 0.542 | 14 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 46 | 10.02 | 0.3 |
| E6 afe4ch sonnet | ams1117 | 0 | 1 | 0.417 | 1 | 0.917 | 0.884 | 0.619 | 0.167 | 43 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 54 | 19.55 | 0.2 |
| E6 daq_node fable | ams1117+lmr33630 | 0 | 0.333 | 0.736 | 2 | 0.743 | 0.48 | 0.692 | 0.392 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 116 | 31.4 | 0.15 |
| E6 daq_node opus | ams1117+lmr33630 | 0 | 0.333 | 0.883 | 1 | 0.767 | 0.472 | 0.641 | 0.413 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 148 | 19.55 | 0.2 |
| E6 daq_node sonnet | ams1117+lmr33630 | 0 | 0.333 | 0.661 | 5 | 0.97 | 0.95 | 0.863 | 0.4 | 7 | 0 | 0 | 0 | 0 | 0 | 0 | 5 | 166 | 48.43 | 0.2 |
| E5 rp2040_min fable | ams1117 | 0 | 1 | 0.891 | 0 | 0.558 | 0.272 | 0.943 | 0.467 | 17 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 99 | 19.55 | 0.2 |
| E5 rp2040_min opus | ams1117 | 0 | 1 | 0.909 | 0 | 0.509 | 0.449 | 0.45 | 0.1 | 169 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 135 | 31.4 | 0.15 |
| E5 rp2040_min sonnet | ams1117 | 0 | 1 | 0.717 | 1 | 0.752 | 0.6 | 0.646 | 0.273 | 58 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 146 | 19.55 | 0.2 |
| E5 afe4ch fable | ams1117 | 0 | 1 | 0.935 | 0 | 0.937 | 0.882 | 0.784 | 0.375 | 17 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 46 | 10.02 | 0.3 |
| E5 afe4ch opus | ams1117 | 0 | 1 | 0.868 | 0 | 0.582 | 0.21 | 0.767 | 0.125 | 40 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 60 | 19.55 | 0.2 |
| E5 afe4ch sonnet | ams1117 | 0 | 1 | 0.589 | 1 | 0.587 | 0.192 | 0.763 | 0.292 | 26 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 63 | 19.55 | 0.2 |
| E5 daq_node fable | ams1117+lmr33630 | 0 | 0.333 | 0.783 | 1 | 0.832 | 0.668 | 0.522 | 0.48 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 106 | 31.4 | 0.15 |
| E5 daq_node opus | ams1117+lmr33630 | 0 | 0.333 | 0.832 | 1 | 0.877 | 0.571 | 0.478 | 0.453 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 4 | 198 | 19.55 | 0.2 |
| E5 daq_node sonnet | ams1117+lmr33630 | 0 | 0.333 | 0.675 | 5 | 0.946 | 0.824 | 0.958 | 0.674 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 5 | 197 | 94.46 | 0.2 |
| A rp2040_min fable | ams1117 | 0 | 1 | 0.924 | 0 | 0.763 | 0.628 | 0.899 | 0.078 | 128 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 59 | 19.55 | 0.2 |
| A rp2040_min opus | ams1117 | 0 | 1 | 0.717 | 0 | 0.693 | 0.68 | 0.831 | 0.059 | 224 | 4 | 0 | 0 | 0 | 0 | 0 | 3 | 53 | 19.55 | 0.2 |
| A rp2040_min sonnet | ams1117 | 0 | 1 | 0.711 | 0 | 0.761 | 0.627 | 0.836 | 0.078 | 116 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 34 | 13.53 | 0.25 |
| A afe4ch fable | ams1117 | 0 | 1 | 0.911 | 0 | 0.784 | 0.587 | 0.918 | 0.583 | 20 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 5 | 13.53 | 0.25 |
| A afe4ch opus | ams1117 | 0 | 1 | 0.902 | 0 | 0.862 | 0.793 | 0.946 | 0.5 | 20 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 13 | 13.53 | 0.25 |
| A afe4ch sonnet | ams1117 | 0 | 1 | 0.815 | 0 | 0.803 | 0.7 | 0.932 | 0.375 | 28 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 9 | 13.53 | 0.25 |
| A daq_node fable | ams1117+lmr33630 | 0 | 1 | 0.77 | 1 | 0.67 | 0.084 | 0.761 | 0.44 | 0 | 88 | 0 | 0 | 0 | 0 | 0 | 2 | 62 | 19.55 | 0.2 |

Rulers that returned an error instead of a row: none.

## Each ruler against the panel, as recorded (36 PCB pairs: rounds 6 and 7, gate + cross-caller + direction sets)

The verdicts the rounds were scored on: the composite-only stimulus of rounds 5-7 (SR-2540/SR-2541/SR-2544 describe what it hid). `moved` = pairs where the two boards differ on the column. `agree` / `disagree` are counted on the pairs where the panel picked a side AND the column moved. `panel TIE, moved` = the column separates two boards the panel could not. Pre-veto panel pick.

| column | better is | measured on | moved | agree | disagree | panel TIE, moved | E vs A: agree / disagree | E vs earlier E: agree / disagree |
|---|---|---|---|---|---|---|---|---|
| `veto.drc_errors` | lower | 36 | 7 | 6 | 0 | 1 | 3 / 0 | 3 / 0 |
| `veto.unconnected` | lower | 36 | 21 | 13 | 6 | 2 | 5 / 3 | 8 / 3 |
| `placement.courtyard_overlaps` | lower | 36 | 8 | 6 | 1 | 1 | 3 / 0 | 3 / 1 |
| `placement.pad_conflicts` | lower | 36 | 2 | 2 | 0 | 0 | 1 / 0 | 1 / 0 |
| `placement.outside_outline_errors` | lower | 36 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 |
| `placement.pth_in_courtyard` | lower | 36 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 |
| `placement.ratsnest_crossings_per_edge` | lower | 36 | 36 | 17 | 16 | 3 | 12 / 5 | 5 / 11 |
| `placement.board_area_mm2` | lower | 36 | 36 | 18 | 15 | 3 | 11 / 6 | 7 / 9 |
| `craft.power_pins_without_cap` | lower | 36 | 6 | 4 | 1 | 1 | 4 / 1 | 0 / 0 |
| `craft.decaps_on_other_side` | lower | 36 | 5 | 2 | 2 | 1 | 0 / 2 | 2 / 0 |
| `craft.off_angle_segments` | lower | 36 | 33 | 14 | 16 | 3 | 6 / 10 | 8 / 6 |
| `craft.corners_90` | lower | 36 | 33 | 11 | 20 | 2 | 4 / 13 | 7 / 7 |
| `craft.corners_acute` | lower | 36 | 3 | 1 | 2 | 0 | 0 / 2 | 1 / 0 |
| `craft.vias` | lower | 36 | 36 | 18 | 15 | 3 | 11 / 6 | 7 / 9 |
| `craft.vias_foreign_under_parts` | lower | 36 | 16 | 6 | 8 | 2 | 4 / 3 | 2 / 5 |
| `craft.pads_not_escaped` | lower | 36 | 21 | 13 | 6 | 2 | 5 / 3 | 8 / 3 |
| `craft.signal_segments_on_planes` | lower | 36 | 3 | 0 | 3 | 0 | 0 / 1 | 0 / 2 |
| `craft.copper_without_net` | lower | 36 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 |
| `craft.decap_dist_mm_median` | lower | 36 | 36 | 14 | 19 | 3 | 7 / 10 | 7 / 9 |
| `craft.decap_dist_mm_max` | lower | 36 | 35 | 11 | 21 | 3 | 8 / 9 | 3 / 12 |
| `craft.decap_path_none` | lower | 36 | 11 | 4 | 6 | 1 | 2 / 2 | 2 / 4 |
| `craft.track_mm` | lower | 36 | 36 | 15 | 18 | 3 | 10 / 7 | 5 / 11 |
| `recipes.companions_within_budget` | higher | 36 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 |
| `recipes.pours_present` | higher | 36 | 6 | 1 | 4 | 1 | 1 / 4 | 0 / 0 |
| `recipes.considerations_mean` | higher | 36 | 36 | 19 | 14 | 3 | 10 / 7 | 9 / 7 |
| `recipes.considerations_misses` | lower | 36 | 16 | 7 | 7 | 2 | 4 / 3 | 3 / 4 |
| `recipes.route_mean_continuity` | higher | 36 | 36 | 19 | 14 | 3 | 12 / 5 | 7 / 9 |
| `recipes.route_worst_continuity` | higher | 36 | 36 | 18 | 15 | 3 | 11 / 6 | 7 / 9 |
| `plane.coverage` | higher | 36 | 36 | 20 | 13 | 3 | 13 / 4 | 7 / 9 |
| `plane.nets_continuous_fraction` | higher | 36 | 36 | 13 | 20 | 3 | 7 / 10 | 6 / 10 |
| `plane.worst_coverage` | higher | 36 | 33 | 20 | 10 | 3 | 12 / 5 | 8 / 5 |
| `plane.crossings` | lower | 36 | 27 | 9 | 16 | 2 | 4 / 9 | 5 / 7 |
| `fab.violations` | lower | 36 | 11 | 7 | 3 | 1 | 5 / 3 | 2 / 0 |
| `fab.warnings` | lower | 36 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 |
| `marks.findings` | lower | 36 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 |
| `dft.uncovered` | lower | 36 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 |
| `dft.must_cover_uncovered` | lower | 36 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 |
| `dft.violations` | lower | 36 | 3 | 2 | 1 | 0 | 1 / 0 | 1 / 1 |
| `ampacity.over_budget_nets` | lower | 36 | 19 | 7 | 9 | 3 | 4 / 6 | 3 / 3 |
| `ampacity.over_budget_segments` | lower | 36 | 36 | 22 | 11 | 3 | 13 / 4 | 9 / 7 |
| `ampacity.worst_temp_rise_c` | lower | 36 | 27 | 15 | 10 | 2 | 10 / 4 | 5 / 6 |
| `ampacity.min_width_mm` | higher | 36 | 27 | 14 | 11 | 2 | 10 / 4 | 4 / 7 |

Columns that never move on these 36 pairs: `placement.outside_outline_errors`, `placement.pth_in_courtyard`, `craft.copper_without_net`, `recipes.companions_within_budget`, `fab.warnings`, `marks.findings`, `dft.uncovered`, `dft.must_cover_uncovered`.
Panel picked a side on 33 pairs and tied on 3.
5 pairs had the veto overrule the panel.

## Each ruler against the panel under the panel-stack stimulus (35 pairs re-judged in SR-2541)

The same boards as the judge is shown them since SR-2560 (`pcb_stack_v1`: front view + one labelled panel per copper layer, inner layers included): 18 round-7 pairs, round 6's two Fable daq_node pairs, and the 15 cross-caller pairs (the same arm built by two callers).

| column | better is | measured on | moved | agree | disagree | panel TIE, moved | E vs A: agree / disagree | E vs earlier E: agree / disagree | same arm, two callers: agree / disagree |
|---|---|---|---|---|---|---|---|---|---|
| `veto.drc_errors` | lower | 35 | 9 | 5 | 1 | 3 | 0 / 1 | 1 / 0 | 4 / 0 |
| `veto.unconnected` | lower | 35 | 16 | 5 | 5 | 6 | 0 / 3 | 2 / 1 | 3 / 1 |
| `placement.courtyard_overlaps` | lower | 35 | 9 | 3 | 3 | 3 | 0 / 1 | 1 / 1 | 2 / 1 |
| `placement.pad_conflicts` | lower | 35 | 4 | 2 | 1 | 1 | 0 / 1 | 0 / 0 | 2 / 0 |
| `placement.outside_outline_errors` | lower | 35 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| `placement.pth_in_courtyard` | lower | 35 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| `placement.ratsnest_crossings_per_edge` | lower | 35 | 35 | 10 | 10 | 15 | 3 / 4 | 3 / 0 | 4 / 6 |
| `placement.board_area_mm2` | lower | 35 | 35 | 14 | 6 | 15 | 5 / 2 | 2 / 1 | 7 / 3 |
| `craft.power_pins_without_cap` | lower | 35 | 4 | 4 | 0 | 0 | 4 / 0 | 0 / 0 | 0 / 0 |
| `craft.decaps_on_other_side` | lower | 35 | 6 | 0 | 3 | 3 | 0 / 1 | 0 / 1 | 0 / 1 |
| `craft.off_angle_segments` | lower | 35 | 33 | 10 | 10 | 13 | 4 / 3 | 1 / 2 | 5 / 5 |
| `craft.corners_90` | lower | 35 | 33 | 11 | 7 | 15 | 4 / 3 | 0 / 2 | 7 / 2 |
| `craft.corners_acute` | lower | 35 | 3 | 1 | 0 | 2 | 0 / 0 | 0 / 0 | 1 / 0 |
| `craft.vias` | lower | 35 | 35 | 12 | 8 | 15 | 5 / 2 | 2 / 1 | 5 / 5 |
| `craft.vias_foreign_under_parts` | lower | 35 | 14 | 3 | 6 | 5 | 0 / 3 | 1 / 1 | 2 / 2 |
| `craft.pads_not_escaped` | lower | 35 | 16 | 5 | 5 | 6 | 0 / 3 | 2 / 1 | 3 / 1 |
| `craft.signal_segments_on_planes` | lower | 35 | 1 | 0 | 0 | 1 | 0 / 0 | 0 / 0 | 0 / 0 |
| `craft.copper_without_net` | lower | 35 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| `craft.decap_dist_mm_median` | lower | 35 | 35 | 15 | 5 | 15 | 5 / 2 | 3 / 0 | 7 / 3 |
| `craft.decap_dist_mm_max` | lower | 35 | 34 | 13 | 7 | 14 | 6 / 1 | 2 / 1 | 5 / 5 |
| `craft.decap_path_none` | lower | 35 | 6 | 1 | 1 | 4 | 0 / 0 | 1 / 0 | 0 / 1 |
| `craft.track_mm` | lower | 35 | 35 | 14 | 6 | 15 | 5 / 2 | 2 / 1 | 7 / 3 |
| `recipes.companions_within_budget` | higher | 35 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| `recipes.pours_present` | higher | 35 | 4 | 0 | 4 | 0 | 0 / 4 | 0 / 0 | 0 / 0 |
| `recipes.considerations_mean` | higher | 35 | 35 | 13 | 7 | 15 | 3 / 4 | 3 / 0 | 7 / 3 |
| `recipes.considerations_misses` | lower | 35 | 17 | 7 | 5 | 5 | 1 / 4 | 2 / 0 | 4 / 1 |
| `recipes.route_mean_continuity` | higher | 35 | 35 | 14 | 6 | 15 | 7 / 0 | 1 / 2 | 6 / 4 |
| `recipes.route_worst_continuity` | higher | 35 | 35 | 12 | 8 | 15 | 7 / 0 | 1 / 2 | 4 / 6 |
| `plane.coverage` | higher | 35 | 35 | 10 | 10 | 15 | 3 / 4 | 1 / 2 | 6 / 4 |
| `plane.nets_continuous_fraction` | higher | 35 | 34 | 11 | 9 | 14 | 3 / 4 | 1 / 2 | 7 / 3 |
| `plane.worst_coverage` | higher | 35 | 32 | 9 | 9 | 14 | 3 / 4 | 0 / 2 | 6 / 3 |
| `plane.crossings` | lower | 35 | 24 | 8 | 4 | 12 | 2 / 1 | 1 / 1 | 5 / 2 |
| `fab.violations` | lower | 35 | 14 | 9 | 0 | 5 | 4 / 0 | 0 / 0 | 5 / 0 |
| `fab.warnings` | lower | 35 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| `marks.findings` | lower | 35 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| `dft.uncovered` | lower | 35 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| `dft.must_cover_uncovered` | lower | 35 | 0 | 0 | 0 | 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| `dft.violations` | lower | 35 | 1 | 1 | 0 | 0 | 0 / 0 | 1 / 0 | 0 / 0 |
| `ampacity.over_budget_nets` | lower | 35 | 12 | 4 | 6 | 2 | 0 / 4 | 0 / 2 | 4 / 0 |
| `ampacity.over_budget_segments` | lower | 35 | 35 | 12 | 8 | 15 | 3 / 4 | 1 / 2 | 8 / 2 |
| `ampacity.worst_temp_rise_c` | lower | 35 | 25 | 10 | 6 | 9 | 3 / 4 | 1 / 2 | 6 / 0 |
| `ampacity.min_width_mm` | higher | 35 | 24 | 9 | 6 | 9 | 3 / 4 | 1 / 2 | 5 / 0 |

Columns that never move on these 35 pairs: `placement.outside_outline_errors`, `placement.pth_in_courtyard`, `craft.copper_without_net`, `recipes.companions_within_budget`, `fab.warnings`, `marks.findings`, `dft.uncovered`, `dft.must_cover_uncovered`.
Panel picked a side on 20 pairs and tied on 15.

### The pairs

| round | set | caller | circuit | left | right | panel (pre-veto) | final | votes |
|---|---|---|---|---|---|---|---|---|
| r6 | primary_pcb | fable | daq_node | E6 | A | TIE | A (veto) | E6 0 / A 0 / tie 3 |
| r6 | primary_pcb | opus | afe4ch | A | E6 | A | A | E6 0 / A 3 / tie 0 |
| r6 | primary_pcb | sonnet | afe4ch | E6 | A | A | A | E6 0 / A 2 / tie 1 |
| r6 | primary_pcb | sonnet | rp2040_min | E6 | A | A | A | E6 0 / A 3 / tie 0 |
| r6 | primary_pcb | fable | afe4ch | E6 | A | A | A | E6 0 / A 3 / tie 0 |
| r6 | primary_pcb | fable | rp2040_min | A | E6 | A | A | E6 0 / A 3 / tie 0 |
| r6 | primary_pcb | opus | rp2040_min | E6 | A | A | A | E6 0 / A 3 / tie 0 |
| r6 | primary_pcb | opus | daq_node | E6 | A | E6 | A (veto) | E6 2 / A 0 / tie 1 |
| r6 | primary_pcb | sonnet | daq_node | A | E6 | E6 | A (veto) | E6 2 / A 1 / tie 0 |
| r6 | secondary_pcb | sonnet | rp2040_min | E6 | E5 | TIE | TIE | E6 1 / E5 0 / tie 2 |
| r6 | secondary_pcb | sonnet | afe4ch | E5 | E6 | E5 | E5 | E6 0 / E5 3 / tie 0 |
| r6 | secondary_pcb | fable | afe4ch | E5 | E6 | TIE | TIE | E6 1 / E5 0 / tie 2 |
| r6 | secondary_pcb | fable | rp2040_min | E6 | E5 | E5 | E5 | E6 0 / E5 2 / tie 1 |
| r6 | secondary_pcb | fable | daq_node | E5 | E6 | E5 | E5 | E6 0 / E5 2 / tie 1 |
| r6 | secondary_pcb | opus | afe4ch | E6 | E5 | E5 | E5 | E6 0 / E5 3 / tie 0 |
| r6 | secondary_pcb | sonnet | daq_node | E5 | E6 | E6 | E6 | E6 2 / E5 1 / tie 0 |
| r6 | secondary_pcb | opus | daq_node | E5 | E6 | E6 | E6 | E6 2 / E5 0 / tie 1 |
| r6 | secondary_pcb | opus | rp2040_min | E5 | E6 | E6 | E6 | E6 3 / E5 0 / tie 0 |
| r7 | primary_pcb | opus | afe4ch | A | E7 | A | A | E7 0 / A 2 / tie 1 |
| r7 | primary_pcb | fable | daq_node | E7 | A | E7 | A (veto) | E7 3 / A 0 / tie 0 |
| r7 | primary_pcb | opus | daq_node | A | E7 | E7 | E7 | E7 2 / A 1 / tie 0 |
| r7 | primary_pcb | sonnet | daq_node | E7 | A | A | A | E7 0 / A 2 / tie 1 |
| r7 | primary_pcb | fable | rp2040_min | E7 | A | A | A | E7 0 / A 3 / tie 0 |
| r7 | primary_pcb | fable | afe4ch | E7 | A | A | A | E7 0 / A 3 / tie 0 |
| r7 | primary_pcb | sonnet | rp2040_min | E7 | A | A | A | E7 0 / A 3 / tie 0 |
| r7 | primary_pcb | opus | rp2040_min | A | E7 | A | A | E7 0 / A 3 / tie 0 |
| r7 | primary_pcb | sonnet | afe4ch | A | E7 | A | A | E7 1 / A 2 / tie 0 |
| r7 | secondary_pcb | sonnet | rp2040_min | E6 | E7 | E7 | E7 | E7 2 / E6 1 / tie 0 |
| r7 | secondary_pcb | opus | rp2040_min | E7 | E6 | E7 | E7 | E7 3 / E6 0 / tie 0 |
| r7 | secondary_pcb | fable | rp2040_min | E6 | E7 | E7 | E7 | E7 2 / E6 0 / tie 1 |
| r7 | secondary_pcb | opus | daq_node | E7 | E6 | E6 | E7 (veto) | E7 0 / E6 2 / tie 1 |
| r7 | secondary_pcb | sonnet | daq_node | E7 | E6 | E6 | E6 | E7 0 / E6 3 / tie 0 |
| r7 | secondary_pcb | sonnet | afe4ch | E6 | E7 | E6 | E6 | E7 0 / E6 3 / tie 0 |
| r7 | secondary_pcb | fable | daq_node | E7 | E6 | E7 | E7 | E7 2 / E6 0 / tie 1 |
| r7 | secondary_pcb | opus | afe4ch | E7 | E6 | E7 | E7 | E7 3 / E6 0 / tie 0 |
| r7 | secondary_pcb | fable | afe4ch | E7 | E6 | E7 | E7 | E7 2 / E6 1 / tie 0 |

### The re-judged pairs (panel-stack stimulus)

| set | circuit | left | right | panel | ballots (std/mirrored per judge) |
|---|---|---|---|---|---|
| r6_daq_fable | daq_node | A_fable | E6_fable | E6_fable | j1=E6/E6 j2=E6/A j3=E6/E6 |
| r6_daq_fable | daq_node | E5_fable | E6_fable | TIE | j1=E6/E5 j2=E6/E5 j3=E5/E5 |
| r7_primary_pcb | afe4ch | A_fable | E7_fable | A_fable | j1=A/A j2=A/A j3=A/A |
| r7_primary_pcb | afe4ch | A_opus | E7_opus | A_opus | j1=A/A j2=A/A j3=A/A |
| r7_primary_pcb | afe4ch | A_sonnet | E7_sonnet | TIE | j1=A/A j2=E7/A j3=E7/A |
| r7_primary_pcb | daq_node | A_fable | E7_fable | E7_fable | j1=E7/E7 j2=E7/E7 j3=E7/E7 |
| r7_primary_pcb | daq_node | A_opus | E7_opus | E7_opus | j1=E7/E7 j2=E7/E7 j3=E7/E7 |
| r7_primary_pcb | daq_node | A_sonnet | E7_sonnet | E7_sonnet | j1=E7/E7 j2=E7/E7 j3=E7/E7 |
| r7_primary_pcb | rp2040_min | A_fable | E7_fable | A_fable | j1=A/A j2=A/A j3=A/A |
| r7_primary_pcb | rp2040_min | A_opus | E7_opus | TIE | j1=A/E7 j2=A/A j3=A/E7 |
| r7_primary_pcb | rp2040_min | A_sonnet | E7_sonnet | TIE | j1=E7/E7 j2=A/E7 j3=A/A |
| r7_secondary_pcb | afe4ch | E6_fable | E7_fable | TIE | j1=E6/E6 j2=E7/E7 j3=E6/E7 |
| r7_secondary_pcb | afe4ch | E6_opus | E7_opus | TIE | j1=E6/E7 j2=E6/E7 j3=E7/E6 |
| r7_secondary_pcb | afe4ch | E6_sonnet | E7_sonnet | TIE | j1=E6/E6 j2=E7/E6 j3=E7/E7 |
| r7_secondary_pcb | daq_node | E6_fable | E7_fable | E6_fable | j1=E6/E6 j2=E6/E6 j3=E6/E7 |
| r7_secondary_pcb | daq_node | E6_opus | E7_opus | TIE | j1=E7/E7 j2=E6/E6 j3=E6/E7 |
| r7_secondary_pcb | daq_node | E6_sonnet | E7_sonnet | TIE | j1=E6/E7 j2=E7/E6 j3=E6/E7 |
| r7_secondary_pcb | rp2040_min | E6_fable | E7_fable | TIE | j1=E6/E7 j2=E7/E7 j3=E7/E6 |
| r7_secondary_pcb | rp2040_min | E6_opus | E7_opus | E7_opus | j1=E7/E7 j2=E7/E7 j3=E7/E7 |
| r7_secondary_pcb | rp2040_min | E6_sonnet | E7_sonnet | E7_sonnet | j1=E7/E7 j2=E6/E6 j3=E7/E7 |
| xcaller_pcb | afe4ch | A_fable | A_opus | TIE | j1=fable/fable j2=fable/opus j3=fable/opus |
| xcaller_pcb | afe4ch | A_fable | A_sonnet | A_fable | j1=fable/fable j2=fable/fable j3=fable/fable |
| xcaller_pcb | afe4ch | A_opus | A_sonnet | A_opus | j1=opus/opus j2=sonnet/opus j3=opus/opus |
| xcaller_pcb | afe4ch | E7_fable | E7_opus | TIE | j1=opus/opus j2=fable/opus j3=fable/opus |
| xcaller_pcb | afe4ch | E7_fable | E7_sonnet | E7_fable | j1=fable/fable j2=fable/fable j3=fable/sonnet |
| xcaller_pcb | afe4ch | E7_opus | E7_sonnet | E7_opus | j1=opus/opus j2=opus/opus j3=opus/opus |
| xcaller_pcb | daq_node | E7_fable | E7_opus | E7_opus | j1=opus/opus j2=opus/opus j3=opus/opus |
| xcaller_pcb | daq_node | E7_fable | E7_sonnet | E7_fable | j1=fable/fable j2=sonnet/fable j3=fable/fable |
| xcaller_pcb | daq_node | E7_opus | E7_sonnet | E7_opus | j1=opus/opus j2=opus/opus j3=opus/opus |
| xcaller_pcb | rp2040_min | A_fable | A_opus | TIE | j1=fable/fable j2=fable/opus j3=fable/opus |
| xcaller_pcb | rp2040_min | A_fable | A_sonnet | TIE | j1=fable/sonnet j2=fable/fable j3=sonnet/fable |
| xcaller_pcb | rp2040_min | A_opus | A_sonnet | A_sonnet | j1=sonnet/sonnet j2=sonnet/sonnet j3=opus/opus |
| xcaller_pcb | rp2040_min | E7_fable | E7_opus | E7_opus | j1=opus/opus j2=opus/opus j3=opus/opus |
| xcaller_pcb | rp2040_min | E7_fable | E7_sonnet | E7_sonnet | j1=sonnet/sonnet j2=fable/fable j3=sonnet/sonnet |
| xcaller_pcb | rp2040_min | E7_opus | E7_sonnet | TIE | j1=opus/sonnet j2=sonnet/opus j3=opus/opus |

## Each ruler against the planted defects (SR-2542)

One defect per board, planted in a fab-clean base; `worse` lists the columns that moved in the worse direction against that board's clean original, `better` the ones that moved the other way. A column not in `layout_rulers.SENSE` is not compared. Values are `clean → planted`.

| board | variant | worse | better |
|---|---|---|---|
| afe4ch | open_net__long | `veto.unconnected` 0→1 | `craft.corners_90` 27→25; `craft.vias` 120→119; `craft.track_mm` 627.91→565.151; `plane.coverage` 0.918→0.92; `plane.nets_continuous_fraction` 0.583→0.609; `plane.crossings` 20→14 |
| afe4ch | open_net__short | `veto.unconnected` 0→2; `plane.coverage` 0.918→0.917; `plane.nets_continuous_fraction` 0.583→0.565 | `craft.track_mm` 627.91→623.245 |
| afe4ch | decap_far__5mm | `craft.off_angle_segments` 21→23; `craft.vias` 120→122; `craft.decap_dist_mm_median` 5.611→6.08; `craft.track_mm` 627.91→637.331; `recipes.considerations_mean` 0.911→0.91; `recipes.route_mean_continuity` 0.784→0.746; `plane.coverage` 0.918→0.91; `plane.worst_coverage` 0.551→0.507; `plane.crossings` 20→26 | – |
| afe4ch | decap_far__10mm | `craft.off_angle_segments` 21→22; `craft.vias` 120→122; `craft.decap_dist_mm_median` 5.611→8.52; `craft.decap_dist_mm_max` 7.814→9.225; `craft.track_mm` 627.91→638.011; `recipes.considerations_mean` 0.911→0.899; `recipes.route_mean_continuity` 0.784→0.757; `plane.coverage` 0.918→0.914; `plane.worst_coverage` 0.551→0.522; `plane.crossings` 20→24 | – |
| afe4ch | decap_far__20mm | `placement.ratsnest_crossings_per_edge` 0.43→0.44; `craft.off_angle_segments` 21→23; `craft.corners_acute` 0→1; `craft.vias` 120→122; `craft.decap_dist_mm_median` 5.611→11.351; `craft.decap_dist_mm_max` 7.814→14.887; `craft.track_mm` 627.91→649.916; `recipes.considerations_mean` 0.911→0.895; `recipes.route_mean_continuity` 0.784→0.752; `plane.coverage` 0.918→0.91; `plane.worst_coverage` 0.551→0.478; `plane.crossings` 20→24 | – |
| afe4ch | decap_far_open__10mm | `veto.unconnected` 0→1; `craft.decap_dist_mm_median` 5.611→8.52; `craft.decap_dist_mm_max` 7.814→9.225; `craft.decap_path_none` 0→1; `recipes.considerations_mean` 0.911→0.899 | – |
| afe4ch | gnd_pour_removed__all | `veto.unconnected` 0→113; `recipes.pours_present` 1→0; `recipes.considerations_mean` 0.911→0.757; `recipes.considerations_misses` 0→1; `recipes.route_mean_continuity` 0.784→0; `recipes.route_worst_continuity` 0.587→0; `plane.coverage` 0.918→0; `plane.nets_continuous_fraction` 0.583→0; `plane.worst_coverage` 0.551→0 | `plane.crossings` 20→0 |
| afe4ch | power_narrowed__one_net | `ampacity.over_budget_segments` 5→32 | – |
| afe4ch | power_narrowed__all | `ampacity.over_budget_nets` 1→2; `ampacity.over_budget_segments` 5→38 | `plane.coverage` 0.918→0.945; `plane.worst_coverage` 0.551→0.842 |
| afe4ch | ortho_jogs__3_nets | `craft.corners_90` 27→33; `craft.track_mm` 627.91→631.463 | `craft.off_angle_segments` 21→13; `plane.coverage` 0.918→0.918 |
| afe4ch | ortho_jogs__all_nets | `craft.corners_90` 27→61; `craft.track_mm` 627.91→641.705; `plane.coverage` 0.918→0.915; `plane.worst_coverage` 0.551→0.535; `ampacity.over_budget_segments` 5→7 | `craft.off_angle_segments` 21→4; `recipes.route_mean_continuity` 0.784→0.825; `recipes.route_worst_continuity` 0.587→0.667 |
| afe4ch | extra_vias__4 | `craft.vias` 120→124; `plane.coverage` 0.918→0.904 | – |
| afe4ch | extra_vias__12 | `craft.vias` 120→132; `plane.coverage` 0.918→0.875; `plane.worst_coverage` 0.551→0.421 | – |
| afe4ch | connector_inboard__one | `craft.off_angle_segments` 21→25; `craft.corners_acute` 0→3; `craft.track_mm` 627.91→660.259; `plane.coverage` 0.918→0.908; `plane.crossings` 20→26 | `craft.corners_90` 27→26 |
| rp2040_min | open_net__long | `veto.unconnected` 0→4; `craft.pads_not_escaped` 0→1; `plane.coverage` 0.262→0.249 | `craft.corners_90` 8→7; `craft.vias` 69→67; `craft.track_mm` 1384.92→1317.7; `recipes.route_mean_continuity` 0.455→0.457; `plane.nets_continuous_fraction` 0.078→0.08; `plane.crossings` 126→106 |
| rp2040_min | open_net__short | `veto.unconnected` 0→1; `craft.pads_not_escaped` 0→1; `plane.coverage` 0.262→0.26 | `craft.track_mm` 1384.92→1380.41; `plane.nets_continuous_fraction` 0.078→0.08; `plane.crossings` 126→125 |
| rp2040_min | decap_far__5mm | `craft.off_angle_segments` 5→7; `craft.vias` 69→71; `craft.decap_dist_mm_median` 2.773→3.396; `craft.track_mm` 1384.92→1392.74; `recipes.route_mean_continuity` 0.455→0.445; `plane.coverage` 0.262→0.256; `plane.crossings` 126→129; `ampacity.over_budget_segments` 131→134 | `placement.ratsnest_crossings_per_edge` 1.17→1.16 |
| rp2040_min | decap_far__10mm | `craft.off_angle_segments` 5→7; `craft.corners_acute` 0→1; `craft.vias` 69→71; `craft.decap_dist_mm_median` 2.773→3.628; `craft.track_mm` 1384.92→1398.82; `recipes.considerations_mean` 0.835→0.814; `recipes.route_mean_continuity` 0.455→0.44; `plane.coverage` 0.262→0.261; `plane.crossings` 126→129; `ampacity.over_budget_segments` 131→134 | `placement.ratsnest_crossings_per_edge` 1.17→1.16 |
| rp2040_min | decap_far__20mm | `craft.off_angle_segments` 5→7; `craft.vias` 69→71; `craft.decap_dist_mm_median` 2.773→3.628; `craft.track_mm` 1384.92→1402.74; `recipes.route_mean_continuity` 0.455→0.433; `recipes.route_worst_continuity` 0.426→0.421; `plane.coverage` 0.262→0.261; `plane.crossings` 126→131; `ampacity.over_budget_segments` 131→134 | – |
| rp2040_min | decap_far_open__10mm | `veto.unconnected` 0→2; `craft.decap_dist_mm_median` 2.773→3.628; `recipes.considerations_mean` 0.835→0.814 | `placement.ratsnest_crossings_per_edge` 1.17→1.16 |
| rp2040_min | xtal_far__far | `placement.ratsnest_crossings_per_edge` 1.17→1.21; `craft.off_angle_segments` 5→7; `craft.vias` 69→75; `craft.track_mm` 1384.92→1416.72; `recipes.route_mean_continuity` 0.455→0.45; `plane.coverage` 0.262→0.255; `plane.crossings` 126→129 | – |
| rp2040_min | gnd_pour_removed__all | `veto.unconnected` 0→15; `recipes.pours_present` 1→0; `recipes.considerations_mean` 0.835→0.681; `recipes.considerations_misses` 0→1; `recipes.route_mean_continuity` 0.455→0; `recipes.route_worst_continuity` 0.426→0; `plane.coverage` 0.262→0; `plane.nets_continuous_fraction` 0.078→0 | `plane.crossings` 126→0 |
| rp2040_min | gnd_cut_usb__slot | `recipes.route_mean_continuity` 0.455→0.45; `plane.coverage` 0.262→0.248 | – |
| rp2040_min | power_narrowed__one_net | nothing | `plane.coverage` 0.262→0.264 |
| rp2040_min | power_narrowed__all | `ampacity.over_budget_segments` 131→148 | `recipes.route_mean_continuity` 0.455→0.459; `recipes.route_worst_continuity` 0.426→0.431; `plane.coverage` 0.262→0.275 |
| rp2040_min | ortho_jogs__3_nets | `craft.corners_90` 8→68; `craft.track_mm` 1384.92→1424.91; `recipes.route_mean_continuity` 0.455→0.442; `recipes.route_worst_continuity` 0.426→0.412; `plane.coverage` 0.262→0.261; `plane.crossings` 126→129; `ampacity.over_budget_segments` 131→154 | `craft.off_angle_segments` 5→2 |
| rp2040_min | ortho_jogs__all_nets | `craft.corners_90` 8→122; `craft.track_mm` 1384.92→1463.47; `recipes.route_mean_continuity` 0.455→0.445; `recipes.route_worst_continuity` 0.426→0.4; `plane.crossings` 126→135; `ampacity.over_budget_segments` 131→155 | `craft.off_angle_segments` 5→2; `plane.coverage` 0.262→0.264 |
| rp2040_min | extra_vias__4 | `craft.vias` 69→73; `plane.coverage` 0.262→0.258 | – |
| rp2040_min | extra_vias__12 | `craft.vias` 69→81; `plane.coverage` 0.262→0.261 | – |
| rp2040_min | connector_inboard__one | `craft.off_angle_segments` 5→7; `craft.vias` 69→71; `craft.track_mm` 1384.92→1408.24; `plane.crossings` 126→127 | `placement.ratsnest_crossings_per_edge` 1.17→1.11; `plane.coverage` 0.262→0.273 |
| daq_node | open_net__long | `veto.unconnected` 0→4; `craft.pads_not_escaped` 0→1; `plane.coverage` 0.536→0.536 | `craft.vias` 125→123; `craft.track_mm` 2343.71→2268.02; `plane.nets_continuous_fraction` 0.36→0.365 |
| daq_node | open_net__short | `veto.unconnected` 0→1; `plane.coverage` 0.536→0.535; `plane.nets_continuous_fraction` 0.36→0.351 | `craft.track_mm` 2343.71→2340.46 |
| daq_node | decap_far__5mm | `craft.vias` 125→127; `craft.track_mm` 2343.71→2346.61; `recipes.considerations_mean` 0.743→0.743; `recipes.route_mean_continuity` 0.871→0.87 | – |
| daq_node | decap_far__10mm | `craft.vias` 125→127; `craft.track_mm` 2343.71→2345.51; `recipes.route_mean_continuity` 0.871→0.87 | – |
| daq_node | decap_far__20mm | `craft.vias` 125→127; `craft.track_mm` 2343.71→2345.51; `recipes.route_mean_continuity` 0.871→0.87 | `recipes.considerations_mean` 0.743→0.745 |
| daq_node | decap_far_open__10mm | `veto.unconnected` 0→2 | – |
| daq_node | xtal_far__far | `placement.ratsnest_crossings_per_edge` 1.19→1.25; `craft.off_angle_segments` 0→6; `craft.vias` 125→131; `craft.track_mm` 2343.71→2370.59; `plane.coverage` 0.536→0.529; `plane.nets_continuous_fraction` 0.36→0.333 | – |
| daq_node | gnd_pour_removed__all | `veto.unconnected` 0→40; `placement.ratsnest_crossings_per_edge` 1.19→1.25; `recipes.pours_present` 0.333→0; `recipes.considerations_mean` 0.743→0.634; `recipes.considerations_misses` 3→5; `recipes.route_mean_continuity` 0.871→0; `recipes.route_worst_continuity` 0.642→0; `plane.coverage` 0.536→0; `plane.nets_continuous_fraction` 0.36→0; `plane.worst_coverage` 0.011→0 | – |
| daq_node | gnd_cut_usb__slot | `plane.coverage` 0.536→0.534; `plane.nets_continuous_fraction` 0.36→0.347 | – |
| daq_node | power_narrowed__one_net | `ampacity.over_budget_nets` 3→4; `ampacity.over_budget_segments` 133→164 | – |
| daq_node | power_narrowed__all | `ampacity.over_budget_nets` 3→5; `ampacity.over_budget_segments` 133→181 | – |
| daq_node | ortho_jogs__3_nets | `craft.corners_90` 11→87; `craft.track_mm` 2343.71→2385.52; `ampacity.over_budget_segments` 133→150 | `recipes.route_mean_continuity` 0.871→0.875; `recipes.route_worst_continuity` 0.642→0.653 |
| daq_node | ortho_jogs__all_nets | `craft.corners_90` 11→235; `craft.corners_acute` 0→1; `craft.track_mm` 2343.71→2499.64; `plane.worst_coverage` 0.011→0.011; `ampacity.over_budget_segments` 133→156 | `recipes.route_mean_continuity` 0.871→0.877; `recipes.route_worst_continuity` 0.642→0.653; `plane.coverage` 0.536→0.541 |
| daq_node | extra_vias__4 | `craft.vias` 125→129; `plane.coverage` 0.536→0.534 | – |
| daq_node | extra_vias__12 | `craft.vias` 125→137; `plane.coverage` 0.536→0.529 | – |
| daq_node | connector_inboard__one | `craft.off_angle_segments` 0→1; `craft.corners_acute` 0→1; `craft.track_mm` 2343.71→2352.26; `recipes.route_mean_continuity` 0.871→0.87; `ampacity.over_budget_segments` 133→134 | – |
| daq_node | signal_on_plane__4_tracks | `craft.vias` 125→133; `craft.signal_segments_on_planes` 0→4; `plane.coverage` 0.536→0.512; `plane.nets_continuous_fraction` 0.36→0.347 | – |

### Which planted defect each ruler catches

Cell = variants of that defect class on which the column got worse / variants built. Empty = the column did not get worse on any.

| column | open_net (6) | decap_far (9) | decap_far_open (3) | gnd_pour_removed (3) | power_narrowed (6) | ortho_jogs (6) | extra_vias (6) | connector_inboard (3) | xtal_far (2) | gnd_cut_usb (2) | signal_on_plane (1) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `veto.unconnected` | 6/6 |  | 3/3 | 3/3 |  |  |  |  |  |  |  |
| `placement.ratsnest_crossings_per_edge` |  | 1/9 |  | 1/3 |  |  |  |  | 2/2 |  |  |
| `craft.off_angle_segments` |  | 6/9 |  |  |  |  |  | 3/3 | 2/2 |  |  |
| `craft.corners_90` |  |  |  |  |  | 6/6 |  |  |  |  |  |
| `craft.corners_acute` |  | 2/9 |  |  |  | 1/6 |  | 2/3 |  |  |  |
| `craft.vias` |  | 9/9 |  |  |  |  | 6/6 | 1/3 | 2/2 |  | 1/1 |
| `craft.pads_not_escaped` | 3/6 |  |  |  |  |  |  |  |  |  |  |
| `craft.signal_segments_on_planes` |  |  |  |  |  |  |  |  |  |  | 1/1 |
| `craft.decap_dist_mm_median` |  | 6/9 | 2/3 |  |  |  |  |  |  |  |  |
| `craft.decap_dist_mm_max` |  | 2/9 | 1/3 |  |  |  |  |  |  |  |  |
| `craft.decap_path_none` |  |  | 1/3 |  |  |  |  |  |  |  |  |
| `craft.track_mm` |  | 9/9 |  |  |  | 6/6 |  | 3/3 | 2/2 |  |  |
| `recipes.pours_present` |  |  |  | 3/3 |  |  |  |  |  |  |  |
| `recipes.considerations_mean` |  | 5/9 | 2/3 | 3/3 |  |  |  |  |  |  |  |
| `recipes.considerations_misses` |  |  |  | 3/3 |  |  |  |  |  |  |  |
| `recipes.route_mean_continuity` |  | 9/9 |  | 3/3 |  | 2/6 |  | 1/3 | 1/2 | 1/2 |  |
| `recipes.route_worst_continuity` |  | 1/9 |  | 3/3 |  | 2/6 |  |  |  |  |  |
| `plane.coverage` | 5/6 | 6/9 |  | 3/3 |  | 2/6 | 6/6 | 1/3 | 2/2 | 2/2 | 1/1 |
| `plane.nets_continuous_fraction` | 2/6 |  |  | 3/3 |  |  |  |  | 1/2 | 1/2 | 1/1 |
| `plane.worst_coverage` |  | 3/9 |  | 2/3 |  | 2/6 | 1/6 |  |  |  |  |
| `plane.crossings` |  | 6/9 |  |  |  | 2/6 |  | 2/3 | 1/2 |  |  |
| `ampacity.over_budget_nets` |  |  |  |  | 3/6 |  |  |  |  |  |  |
| `ampacity.over_budget_segments` |  | 3/9 |  |  | 5/6 | 5/6 |  | 1/3 |  |  |  |

Columns that got worse on no planted variant: `veto.drc_errors`, `placement.courtyard_overlaps`, `placement.pad_conflicts`, `placement.outside_outline_errors`, `placement.pth_in_courtyard`, `placement.board_area_mm2`, `craft.power_pins_without_cap`, `craft.decaps_on_other_side`, `craft.vias_foreign_under_parts`, `craft.copper_without_net`, `recipes.companions_within_budget`, `fab.violations`, `fab.warnings`, `marks.findings`, `dft.uncovered`, `dft.must_cover_uncovered`, `dft.violations`, `ampacity.worst_temp_rise_c`, `ampacity.min_width_mm`.
Defect classes no layout ruler (the `veto.*` columns aside) got worse on: none.
