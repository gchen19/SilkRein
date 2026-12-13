# Ballot 2 results: schematic human-anchor, text-legibility pairs (SR-3432)

Voted 2026-12-11, 40 of 40 answered, 8 min in total (median about 7 s a pair). Build `a0ab8bf24cdc`.
Answers: `answers.json`. The tables below are the unedited output of `score_ballot.py`.

## Result

- **Valid.** All 4 pixel-identical controls were TIE.
- **The human called every judged pair a TIE: 0 head / 36 TIE / 0 base.** No reasons were given.
- **The judge picked head on 26 of the 36.** All 26 are tie-moves, with no flips. Tie-move rate 72 %, against
  the pre-registered threshold of 50 %. Per the pre-registration this is reported as **"the judge sees
  differences a human does not weigh"**, not as an anchoring failure.
- **The pairs are not identical.** Each judged pair differs by 199 to 4,956 pixels (the controls by 0). The
  differences are label positions in a box as small as 27 × 16 px, on sheets of about 1.5 Mpx. The voter's note
  on submitting: "they're all the same".

## What this means

1. **SR-2387 and SR-2310 (label clearance) made no difference a human reader noticed** at whole-sheet viewing
   scale. The judge's head wins on those PRs (SR-2387 6/11, SR-2310 20/25 of this draw) were real pixel
   differences with no human-visible value.
2. **The judge cannot be used to rank text-nudge changes.** A head verdict on a pair like these does not
   predict a human preference. Treat a judge win on a label-only PR as a tie unless the sheet shows a
   collision a reader would see.
3. **Priorities 1–2 are still untested.** No pair here held text a human found illegible on either side, so
   this ballot says nothing about whether the judge and a human agree when text *is* unreadable. A test of that
   needs pairs whose base side has a visible collision (struck label, text over a wire), not a clearance nudge.

40 of 40 answered

| page | pair | human | judge | vs judge | reason |
|---|---|---|---|---|---|
| p09 | ctl_p2310_hysteresis_comparator_base | **TIE** | TIE | agree |  |
| p24 | ctl_p2310_mcu_vcap_base | **TIE** | TIE | agree |  |
| p30 | ctl_p2387_flasher_astable_head | **TIE** | TIE | agree |  |
| p16 | ctl_p2387_ldo_3v3_board_head | **TIE** | TIE | agree |  |
| p01 | p2310_bias_string | **TIE** | head | tie-move |  |
| p34 | p2310_bjt_current_mirror | **TIE** | head | tie-move |  |
| p04 | p2310_boot_strap_button | **TIE** | head | tie-move |  |
| p02 | p2310_bus_with_third_consumer | **TIE** | TIE | agree |  |
| p38 | p2310_crystal_lse_32k | **TIE** | head | tie-move |  |
| p29 | p2310_crystal_rotated | **TIE** | head | tie-move |  |
| p28 | p2310_debug_header_cortex10 | **TIE** | head | tie-move |  |
| p07 | p2310_debug_header_updi3 | **TIE** | head | tie-move |  |
| p23 | p2310_diff_pair_mirror | **TIE** | head | tie-move |  |
| p39 | p2310_flasher_astable | **TIE** | TIE | agree |  |
| p15 | p2310_hysteresis_comparator | **TIE** | head | tie-move |  |
| p32 | p2310_i2c_pullup_pair | **TIE** | head | tie-move |  |
| p22 | p2310_led_single_sink | **TIE** | head | tie-move |  |
| p35 | p2310_lm2662 | **TIE** | TIE | agree |  |
| p26 | p2310_mcu_dec_bank | **TIE** | head | tie-move |  |
| p06 | p2310_mcu_decoupling_congestion | **TIE** | TIE | agree |  |
| p37 | p2310_mcu_vcap | **TIE** | head | tie-move |  |
| p19 | p2310_mosfet_high_side_switch | **TIE** | head | tie-move |  |
| p10 | p2310_push_pull_output | **TIE** | head | tie-move |  |
| p21 | p2310_signal_bus_crossing | **TIE** | head | tie-move |  |
| p17 | p2310_signal_chain_3block | **TIE** | head | tie-move |  |
| p03 | p2310_tps546c25 | **TIE** | TIE | agree |  |
| p18 | p2310_usb_front_end_c | **TIE** | head | tie-move |  |
| p31 | p2310_wheatstone_bridge_rail | **TIE** | head | tie-move |  |
| p40 | p2310_window_comparator | **TIE** | head | tie-move |  |
| p33 | p2387_bq25622_charger | **TIE** | head | tie-move |  |
| p05 | p2387_bus_with_third_consumer | **TIE** | head | tie-move |  |
| p36 | p2387_debug_header_bdm26 | **TIE** | head | tie-move |  |
| p27 | p2387_debug_header_updi3 | **TIE** | head | tie-move |  |
| p20 | p2387_diff_pair_mirror | **TIE** | TIE | agree |  |
| p14 | p2387_ferrite_bead_pi | **TIE** | TIE | agree |  |
| p12 | p2387_flasher_astable | **TIE** | head | tie-move |  |
| p08 | p2387_i2c_bidir_ports | **TIE** | head | tie-move |  |
| p11 | p2387_ldo_3v3_board | **TIE** | TIE | agree |  |
| p13 | p2387_mcu_decoupling_congestion | **TIE** | TIE | agree |  |
| p25 | p2387_qspi_flash_quad | **TIE** | TIE | agree |  |

controls: 4 of 4 TIE (a preference on one is a false preference)

| set | n | agree | tie-move | flip | human head / tie / base | judge head / tie / base | sign test (human) |
|---|---|---|---|---|---|---|---|
| p2310 | 25 | 5 | 20 | 0 | 0 / 25 / 0 | 20 / 5 / 0 | p = 1.000 |
| p2387 | 11 | 5 | 6 | 0 | 0 / 11 / 0 | 6 / 5 / 0 | p = 1.000 |
| pooled | 36 | 10 | 26 | 0 | 0 / 36 / 0 | 26 / 10 / 0 | p = 1.000 |

time: 8 min
