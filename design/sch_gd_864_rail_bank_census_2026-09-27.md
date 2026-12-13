# SR-864 item 2: `align_rail_banks` trigger census (2026-09-27)

Base: `origin/main` @ `c079d2de`. Probe: `kicad_mcp/scripts/probe_864_rail_bank_census.py`.

## Question

Item 1 (PR SR-1093) made `align_rail_banks` survive the post-solve cap passes.
Item 2 asks for it to become a registry lever. The open problem, raised in the
09-06 and 09-19 comments, is that nobody had named a real bank-pattern fixture.
`mcu_quad_decoupling` is the issue's own negative control: its hand gold is
pin-local, so the lever "beating" it means the lever is wrong there.

## Method

1. **Trigger census** (topology only, all 104 fixtures including the large
   tier): does `derive_rail_bank_alignment` (grouping.py) emit a group?
2. **Measure** each routine-tier fixture where it fires. Build its **recorded
   combo** (`tests/goldens/sch_gd_emit/<fx>.combo.json`) through
   `selection._build_candidate` (the registry's candidate frame) with the kwarg
   OFF and ON, and report:
   * `scorecard.regularity_metrics`: `rail_lines_max` and `shared_row_frac`;
   * **bank lines**: distinct snapped cross-axis coordinates among each bank's
     members. 1 means the bank ships as one row or column. Measured for OFF,
     ON, and the **hand sheet** (`hand_wired`, else `good_placement`, else
     `good_placement_wip`; tps56a37's `good_placement` does not parse, so the
     WIP sheet is used);
   * the serialized lex `(lethal, HARD, SOFT, COSMETIC)` OFF → ON, and whether
     the default `_override_holds` guard accepts ON over OFF.

## Result 1: the kwarg's grouping over-fires

38/104 fixtures fire (35 routine; 3 large-tier ones, the solar_charger sheets,
were not built). The grouping is "same net signature, 2 pads, touches a rail".
It does not check part type, so it also groups `C2+U1` (ferrite_bead_pi),
`D1+L1` (mosfet_low_side_switch), `Cout+Rload` (series_vref), `C8+R1`
(lt8640) and `C+J` (ldo_3v3_board).

## Result 2: the measurement table (routine tier, recorded combo)

`rail_lines_max` and bank lines are given as off/on/hand; lower is more
regular. `lex` is the candidate-frame serialized lex.

| fixture | rail_lines_max | bank lines | lex off → on | guard |
|---|---|---|---|---|
| adp5052 | 3/3/3 | 2/1/2; 2/1/2 | (0,0,4,31) → (0,4,8,31) | declined |
| bq25622 | 3/3/3 | 1/1/1; 2/1/1 | (0,0,11,11) → (0,0,10,11) | holds |
| bq25622_charger | 2/2/2 | 1/1/1 | = | holds |
| bus_with_third_consumer | 4/4/4 | 2/2/2 | (0,0,0,4) → (0,0,1,4) | holds |
| diff_pair_mirror | 3/3/3 | 2/2/2 | = (no move) | holds |
| dual_ic_star_ground | 2/2/3 | 1/1/1 | = (no move) | holds |
| dual_ldo_power_tree | 4/2/4 | 2/1/1; 2/1/2; 2/1/1 | (0,0,0,8) → (0,0,0,10) | declined |
| ferrite_bead_pi | 3/3/3 | 2/2/2 | = | holds |
| **four_sided_chip** | 6/3/6 | 3/1/**4** | (0,0,0,2) → (0,3,2,7) | declined |
| lc_output_filter | 3/3/– | 2/2/– | = | holds |
| ldo_3v3_board | 3/3/2 | 2/1/2; 2/1/2 | (0,0,3,3) → (0,1,3,4) | declined |
| lmr33630 | 3/3/4 | 2/1/2; 2/1/2 | (1,0,0,13) → (0,0,0,8) | declined |
| lt8640 | 3/3/4 | 1/1/2; 1/1/1 | (0,0,0,7) → (0,0,0,9) | holds |
| lt8640s | 4/3/3 | 2/1/2; 2/1/1 | (0,0,3,15) → (0,1,3,13) | declined |
| **ltm4644** | 3/2/3 | 2/1/**2** | (0,0,76,16) → (0,0,76,20) | holds |
| max38641 | 4/3/– | 2/1/– | (0,0,0,10) → (0,0,0,11) | holds |
| **mcu_decoupling_congestion** | 14/6/14 | 9/1/**9** | (0,0,12,18) → (0,0,12,33) | holds |
| **mcu_quad_decoupling** | 5/4/7 | 2/1/**4** | (0,0,0,1) → (0,0,4,0) | declined |
| mosfet_low_side_switch | 1/1/1 | 1/1/1 | = | holds |
| qspi_flash_quad | 4/3/– | 2/1/– | (0,0,16,2) → (0,0,16,4) | holds |
| regulator_with_fb_and_indicator | 3/3/3 | 1/1/1; 1/1/1 | = | holds |
| same_net_doubled_wire | 5/3/3 | 3/1/**1** | (0,0,1,3) → (0,1,1,7) | declined |
| series_vref | 3/2/– | 2/1/– | (0,0,3,1) → (0,0,3,3) | holds |
| signal_bus_crossing | 4/3/4 | 2/2/2 | (0,0,0,3) → (0,0,0,2) | holds |
| signal_chain_3block | 6/4/– | 3/1/– | (0,0,0,5) → (0,0,0,7) | declined |
| tps546c23 | 6/5/5 | 2/1/2; 2/1/2 | (0,0,4,30) → (0,3,2,31) | declined |
| tps546c25 | 7/4/6 | 2/1/3; 5/1/3 | (0,1,9,19) → (2,4,10,41) | declined |
| tps56a37 | 4/3/4 | 2/1/2; 2/1/2 | (1,0,10,14) → (1,0,11,12) | declined |
| **tps59124** | 5/4/4 | 2/1/**1** | (0,0,2,54) → (0,0,6,46) | holds |
| tps61088 | 3/3/3 | 2/1/1 | (0,0,2,11) → (0,0,2,17) | holds |
| tps61235 | 4/4/3 | 1/1/1 | = | holds |
| **tps65263** | 4/4/4 | 2/1/**3** | (0,2,4,31) → (0,3,4,37) | declined |
| **tps7h4012** | 4/3/4 | 3/1/3; 2/1/2 | (0,0,3,22) → (0,0,3,28) | declined |
| vdda_0r_filter | 3/3/– | 1/1/– | = | holds |
| vdda_bead_filter | 3/3/– | 1/1/– | (0,0,3,1) → (0,0,3,1) | holds |

(`=` means an identical lex; `–` means the fixture has no hand sheet.)

Readings:

* **The kwarg alone is not shippable as a lever.** Its triggered set includes
  every pin-local control (bold). On two of them, `mcu_decoupling_congestion`
  (bank 9 → 1 against a hand 9) and `ltm4644`, the default guard **accepts**
  the change. That is exactly the acceptance's "mcu_quad is not forced into a
  row" failure, just on other fixtures. A trigger narrower than
  `derive_rail_bank_alignment` is required.
* **The split is topological.** Across the 50 bank groups the hand-drawn bank
  lines separate cleanly on one property: **how many pads of the IC sit on the
  bank's rail.**
  * Per-pin decoupling (the IC has ≥2 pads on the rail): hand bank lines are
    4 / 4 / 9 / 2 / 3 / 3 on mcu_quad, four_sided, congestion, ltm4644,
    tps65263 and tps7h4012. The hand keeps them pin-local.
  * A single IC pin: the hand draws the bank as one line where it differs
    from the machine (tps59124 VOUT2 1, dual_ldo 1V8/5V 1, bq25622 SYS 1,
    same_net_doubled_wire 1). tps61088's bank is also 1 by hand, but its rail
    is on 3 IC pads.
  * One cap per IC on a shared rail (bus_with_third_consumer,
    signal_bus_crossing, diff_pair_mirror, qspi, signal_chain_3block): hand 2,
    i.e. per-IC decoupling.
* **A candidate-frame positive exists: `tps59124`.** VOUT2 C3/C4 has bank
  lines 2 → 1 (hand 1), `rail_lines_max` 5 → 4 (hand 4), `shared_row_frac`
  0.292 → 0.542 (hand 0.542), and the default guard holds with the candidate
  lex (0,0,2,54) → (0,0,6,46). Result 4 shows this does not survive to the
  shipped sheet.

## Result 3: a narrowed trigger separates the controls (prototyped, not shipped)

`single_pin_banks` in the probe script keeps only the banks whose every
non-ground signature net reaches **exactly one** multi-pin part, on **exactly
one** pad. It fires on 14 fixtures: adp5052, bq25622, bq25622_charger,
dual_ldo_power_tree, ldo_3v3_board, max38641,
regulator_with_fb_and_indicator, same_net_doubled_wire, series_vref,
tps546c25 (the VOUT bank only), tps59124, tps61235, vdda_0r_filter and
vdda_bead_filter. It fires on **none** of the six pin-local controls and none
of the five multi-IC rails. That is the guard the acceptance asks for
("mcu_quad is NOT forced into a row"), and it is worth reusing if this lever
is attempted again.

The lever was then prototyped: `registry.LEVERS` rank 19 `align_rail_banks`,
using that trigger, the candidate `_merge({"align_rail_banks": True})`, the
improvement "`rail_lines_max` strictly down", and the default `GuardPolicy()`.
Unit tests passed and the size ratchet was OK.

## Result 4: the production pick moves on 2 fixtures, and both are bad trades

`verification.golden.select_combo` (the production selector plus rescue) on
the 14 triggering fixtures: 12 were unchanged and 2 moved.

| fixture | recorded combo | new pick |
|---|---|---|
| series_vref | `{}` | `{align_rail_banks, connection_aware_orient}` |
| tps59124 | `{derake_body_ride, port_labels}` | `{port_labels, align_rail_banks, host_nudge}` |

Scoring the **shipped** emit with the full `diagnose` lens
(`registry._diag_lex_final`'s frame; `probe_864_rail_bank_census.py --ship`):

| fixture | combo | diag lex (L,H,S,C) | rail_lines_max | HARD kinds |
|---|---|---|---|---|
| tps59124 | recorded | (0, **31**, 7, 43) | 5 | label_over_pin_text 17, label_inside_body 14 |
| tps59124 | recorded + arb | (0, **34**, 7, 35) | 4 | +1 / +1, **+1 wire_through_own_power_body** |
| tps59124 | new pick | (0, **33**, 7, 35) | 4 | label_over_pin_text 18, label_inside_body 15 |
| tps59124 | new pick − arb | (0, **27**, 9, 44) | 5 | label_over_pin_text 15, label_inside_body 12 |
| series_vref | recorded | (0, 0, 4, 2) | 3 | – |
| series_vref | new pick | (0, 0, 4, **4**) | 2 | – |
| series_vref | new pick − arb | (0, 0, 4, 2) | 3 | – |

* **tps59124: the lever costs HARD on the sheet that ships.** It adds +2 over
  the recorded pick, +3 when merged directly onto the recorded combo, and +6
  against the same pick without it. The added defects (labels over pin text
  and inside bodies, and one wire through its own power body) are kinds the
  **candidate-frame** production lex does not price, which is why the default
  guard read HARD 0 → 0 and accepted. The render
  (`kicad_mcp/renders/schematic/2026-09-28/864_align_rail_banks/`, gitignored)
  agrees: C3/C4 do share a row, but the value/reference text piles up
  ("Q4 100uF", "VOUT2 C3 VFB1", "0.1uF" over C8/R4). It is not a better
  sheet.
* **series_vref: the only clean mover is not a bank.** Its "bank" is
  `Cout + Rload`, an output cap and a load resistor, with no hand sheet to
  confirm the idiom. `rail_lines` 3 → 2 costs +2 COSMETIC, and nothing on
  the hand side says that row is wanted.

## Decision: STOP; do not enrol the lever

The plan's decision point asks for a fixture that shows a `rail_lines`
improvement **without a lethal/HARD regression**. The hand-confirmed positive
regresses HARD on the shipped frame, and the only fixture that doesn't is a
pseudo-bank. The prototype was backed out: no product code, lever, tests or
golden changes ship with this note. Only the census script ships.

Side observation (not acted on): on tps59124, `{port_labels, host_nudge}`
alone ships HARD 27, below the recorded pick's 31. The selector reaches
`host_nudge` only via this lever's fold path today.

## What would unblock item 2

1. **A ship-frame guard.** Give the lever a final-frame (lethal, HARD) check
   with the full diagnose lens (the `_diag_lex_final` path that
   `soft_final_frame` / SR-1661's name lens already use). That would have
   declined tps59124 here. With it, the lever fires on series_vref alone, so
   the next item is also needed.
2. **Room for the row.** The bank row is formed, but the label/text placement
   around the moved caps is not re-solved for it. The HARD delta is text over
   pins and inside bodies, not wiring. That is the SR-687 seam again, one layer
   later than item 1 fixed it.
3. **Part-type awareness in `derive_rail_bank_alignment`.** It groups
   `C2+U1`, `D1+L1`, `Cout+Rload`, `C8+R1` and `C+J` (Result 1). Restricting
   it to capacitor-only banks would drop series_vref and the others.
4. Judge any future pick with SR-1743's preference model: the lex scores
   placement changes at chance (SR-1718), and `rail_lines` is a regularity
   number, not a preference signal.

## Caveats

* The large tier (solar_charger_full, solar_charger_pd, solar_mcu_display)
  was trigger-censused but not built. The narrowed trigger fires on none of
  those three.
* tps546c25's `select_combo` took 4.6 h on a loaded box (load average 50-70).
  Its pick was unchanged.
* Candidate-frame `rail_lines_max` for mcu_quad_decoupling reads 5 → 4 here,
  against the 6 → 4 reported in the issue for the plain `_run_once` frame.
  The frames differ (the candidate frame turns the cosmetic last actors off);
  the direction agrees.
