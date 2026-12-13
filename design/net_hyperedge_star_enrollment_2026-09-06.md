# `net_hyperedge_star` enrollment measurement — SR-827 (2026-09-06)

**Verdict: leave the lever OFF. Do not enroll it — not as a default, and not as
a registry/rescue lever on these numbers.** Enrolled at each fixture's recorded
combo it regresses LETHAL/HARD on 8 of 101 routine fixtures (corpus ship-lens
totals L 0→10, H 4→14), improves HARD on exactly one (`tps65263`, and that win
is a sprawl), and does **not** subsume `decap_anchor` (star-alone is worse than
decap-alone on 8 of the 9 fixtures whose recorded combo carries `decap_anchor`).

Worktree `~/SilkRoute-wt827`, branch
`fix/827-sch-gd-placement-a-net-is-modelled-as-a`, base `53b8e4f1`. Every
script asserts `"wt827" in kicad_mcp.__path__[0]`.

## 0. Reachability + OFF byte-identity (deliverable 1)

* `net_hyperedge_star` is a parameter of `glue._run_once` (default `False`) and
  is in `gd_bridge.known_lever_names()`, i.e. reachable through the MCP
  `build_project(sch_gd_levers=...)` seam (SR-1438).
* `i2c_pullup_pair` at its recorded combo: `check_emit_golden` → byte-identical
  to the committed canonical golden (= `main`'s emit); adding
  `net_hyperedge_star=False` → same sha `9aba85e4d7e8`; `=True` → `c7934ad228af`
  (the lever is live).

## 1. Method

* **Fixtures:** every fixture with a recorded combo,
  `tests/goldens/sch_gd_emit/<fx>.combo.json` — 101. The 3 `large`-tier
  fixtures (`solar_charger_full`, `solar_mcu_display`, `solar_charger_pd`) have
  no combo golden and were not built (36 min per 3-arm row per SR-827's comment).
* **Arms:** `recorded combo + {net_hyperedge_star: False}` vs `… True`, built
  with `emit_cache.cached_run_once` (explicit levers; never a bare
  `run_on_spec`, which is the auto-select sweep).
* **Lens — PRODUCTION scorer, two frames, both reported:**
  * `ship` = `verification.invariants.shipped_lex` — ship frame
    (`golden.SERIALIZE_KW`: center + crossing-stub relocate + horizontal fields +
    pierce_clear, faithful `driven_power_nets`), canonical `score_schematic`
    defaults. **This is the frame the corpus lethal/HARD floor asserts on and is
    the headline lens here.**
  * `sel` = `verification.invariants.serialized_lex` (= `scoring._serialized_lex`)
    — the selector's legacy frame, the one the issue calls "serialized lex".
  * Neither is the diag lens (`corpus_render.diagnose`), which is a superset;
    nothing here is comparable to a diagnose-lens number.
  * Lex tuple = `(lethal, hard, soft, cosmetic)`; "better"/"worse" is the
    lexicographic tuple order, per fixture.
* **Wire-defect count:** `scoring._orient_override_metrics` =
  `(overlay_short, wire_over_foreign_pin, wire_over_pin_stub, wire_through_body,
  wire_on_body)` on the selector frame.
* Box load ~30 at start; one process, no xdist; the 101-row sweep took ~34 min
  wall (10:06→10:40); the 2×2 grid + kind probe + renders another ~13 min.

## 2. Corpus A/B — OFF vs ON at the recorded combo

rows: 101   ship-lens: {'worse': 32, 'same': 57, 'better': 12}   selector-lens: {'worse': 31, 'same': 56, 'better': 14}

LETHAL/HARD movers (either lens):
adp5052 [ship] (L,H) [0, 0] -> [1, 0]  REGRESSION
adp5052 [sel] (L,H) [0, 0] -> [1, 0]  REGRESSION
debug_header_cortex10 [ship] (L,H) [0, 0] -> [0, 1]  REGRESSION
debug_header_cortex10 [sel] (L,H) [0, 0] -> [0, 1]  REGRESSION
flasher_astable [ship] (L,H) [0, 0] -> [0, 2]  REGRESSION
flasher_astable [sel] (L,H) [0, 0] -> [0, 3]  REGRESSION
indicator_not_anchored [sel] (L,H) [0, 0] -> [0, 1]  REGRESSION
lmr33630 [ship] (L,H) [0, 0] -> [1, 0]  REGRESSION
ltm4644 [ship] (L,H) [0, 0] -> [5, 9]  REGRESSION
ltm4644 [sel] (L,H) [0, 0] -> [5, 9]  REGRESSION
max38641 [ship] (L,H) [0, 0] -> [1, 0]  REGRESSION
max38641 [sel] (L,H) [0, 0] -> [1, 0]  REGRESSION
mcu_decoupling_congestion [ship] (L,H) [0, 0] -> [1, 0]  REGRESSION
mcu_decoupling_congestion [sel] (L,H) [0, 0] -> [1, 0]  REGRESSION
tps546c23 [sel] (L,H) [0, 0] -> [0, 1]  REGRESSION
tps546c25 [ship] (L,H) [0, 2] -> [1, 1]  REGRESSION
tps546c25 [sel] (L,H) [0, 2] -> [1, 1]  REGRESSION
tps65263 [ship] (L,H) [0, 1] -> [0, 0]  improvement
tps65263 [sel] (L,H) [0, 3] -> [0, 0]  improvement

| fixture | recorded combo | ship OFF | ship ON | ship | sel OFF | sel ON | sel | hyg OFF | hyg ON | hyg |
|---|---|---|---|---|---|---|---|---|---|---|
| adp5052 | `{}` | [0, 0, 4, 33] | [1, 0, 4, 35] | worse | [0, 0, 4, 33] | [1, 0, 4, 35] | worse | [0, 0, 0, 3, 3] | [0, 0, 0, 0, 0] | better |
| back_to_back_fet | `{"port_labels": true}` | [0, 0, 0, 7] | [0, 0, 0, 1] | better | [0, 0, 0, 7] | [0, 0, 0, 3] | better | [0, 0, 0, 0, 0] | [1, 0, 0, 0, 0] | worse |
| bq25622 | `{"label_outward_justify": true}` | [0, 0, 11, 11] | [0, 0, 12, 16] | worse | [0, 0, 11, 11] | [0, 0, 12, 16] | worse | [0, 0, 0, 0, 0] | [2, 0, 0, 0, 0] | worse |
| bq25622_charger | `{"joint_power_annotation": true, "port_labels": true}` | [0, 0, 8, 13] | [0, 0, 8, 14] | worse | [0, 0, 8, 13] | [0, 0, 8, 14] | worse | [2, 0, 0, 0, 0] | [2, 0, 0, 0, 0] | same |
| bus_with_third_consumer | `{"connection_aware_orient": true, "pin_anchor": true, "port_labels": true}` | [0, 0, 0, 6] | [0, 0, 0, 6] | same | [0, 0, 0, 7] | [0, 0, 0, 8] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| crystal_damping_r | `{}` | [0, 0, 0, 1] | [0, 0, 0, 3] | worse | [0, 0, 0, 3] | [0, 0, 0, 5] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| debug_header_bdm26 | `{"connection_aware_orient": true, "power_glyph_avoid_pierce": true, "power_glyph_destack": true}` | [0, 0, 13, 6] | [0, 0, 14, 6] | worse | [0, 0, 13, 6] | [0, 0, 14, 6] | worse | [0, 1, 0, 0, 0] | [0, 0, 0, 0, 0] | better |
| debug_header_cortex10 | `{"power_glyph_avoid_pierce": true}` | [0, 0, 14, 3] | [0, 1, 14, 2] | worse | [0, 0, 14, 3] | [0, 1, 14, 2] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 1] | worse |
| dual_ldo_power_tree | `{"align_decaps": true, "cap_caption_decrowd": true, "decap_anchor": true}` | [0, 0, 0, 9] | [0, 0, 0, 10] | worse | [0, 0, 0, 9] | [0, 0, 0, 10] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| flasher_astable | `{}` | [0, 0, 0, 5] | [0, 2, 0, 4] | worse | [0, 0, 0, 7] | [0, 3, 0, 9] | worse | [0, 0, 0, 2, 0] | [0, 0, 0, 2, 0] | same |
| four_sided_chip | `{"connection_aware_orient": true, "decap_power_hop": true, "port_labels": true}` | [0, 0, 0, 3] | [0, 0, 0, 3] | same | [0, 0, 0, 2] | [0, 0, 0, 3] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| i2c_bidir_ports | `{"port_labels": true, "power_glyph_avoid_pierce": true}` | [0, 0, 0, 6] | [0, 0, 0, 5] | better | [0, 0, 0, 6] | [0, 0, 0, 5] | better | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| i2c_pullup_pair | `{}` | [0, 0, 4, 1] | [0, 0, 4, 3] | worse | [0, 0, 4, 1] | [0, 0, 4, 3] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 1, 1] | worse |
| indicator_not_anchored | `{"decap_anchor": true, "port_labels": true, "power_avoid_wires": true, "power_glyph_avoid_pierce": true}` | [0, 0, 0, 2] | [0, 0, 0, 3] | worse | [0, 0, 0, 2] | [0, 1, 0, 1] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| instrumentation_amp | `{"connection_aware_orient": true, "port_labels": true}` | [0, 0, 12, 6] | [0, 0, 13, 10] | worse | [0, 0, 12, 5] | [0, 0, 13, 9] | worse | [0, 0, 0, 0, 1] | [0, 0, 0, 0, 0] | better |
| ldo_3v3_board | `{"decap_power_hop": true, "power_glyph_avoid_pierce": true}` | [0, 0, 3, 3] | [0, 0, 3, 5] | worse | [0, 0, 3, 3] | [0, 0, 3, 5] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| led_bank4 | `{"port_labels": true}` | [0, 0, 6, 10] | [0, 0, 6, 9] | better | [0, 0, 6, 10] | [0, 0, 6, 9] | better | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| lmr33630 | `{"connection_aware_orient": true, "pin_anchor": true}` | [0, 0, 0, 10] | [1, 0, 0, 4] | worse | [0, 0, 0, 10] | [0, 0, 0, 4] | better | [0, 0, 0, 0, 0] | [1, 0, 0, 0, 0] | worse |
| lt3045 | `{"port_labels": true}` | [0, 0, 2, 17] | [0, 0, 1, 11] | better | [0, 0, 2, 17] | [0, 0, 1, 11] | better | [0, 0, 0, 0, 0] | [1, 0, 0, 0, 0] | worse |
| lt8640 | `{"decap_anchor": true, "lane_arbiter": true, "pin_anchor": true, "port_labels": true}` | [0, 1, 0, 9] | [0, 1, 0, 11] | worse | [0, 1, 0, 8] | [0, 1, 0, 10] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| lt8640s | `{"pin_anchor": true, "port_labels": true}` | [0, 0, 3, 16] | [0, 0, 3, 11] | better | [0, 0, 3, 16] | [0, 0, 3, 11] | better | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| ltm4644 | `{"interior_pin_labels": true}` | [0, 0, 84, 13] | [5, 9, 71, 20] | worse | [0, 0, 84, 12] | [5, 9, 71, 19] | worse | [0, 0, 0, 0, 0] | [1, 0, 0, 6, 7] | worse |
| max38641 | `{"derake_body_ride": true, "joint_power_annotation": true, "port_labels": true}` | [0, 0, 0, 11] | [1, 0, 0, 15] | worse | [0, 0, 0, 11] | [1, 0, 0, 15] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| mcu_dec_bank | `{"port_labels": true}` | [0, 0, 8, 7] | [0, 0, 8, 6] | better | [0, 0, 8, 7] | [0, 0, 8, 6] | better | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| mcu_decoupling_congestion | `{"derake_body_ride": true, "port_labels": true}` | [0, 0, 12, 18] | [1, 0, 12, 17] | worse | [0, 0, 12, 18] | [1, 0, 12, 17] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| mcu_reset_supervisor | `{"label_outward_justify": true}` | [0, 0, 7, 1] | [0, 0, 6, 1] | better | [0, 0, 7, 1] | [0, 0, 6, 1] | better | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| mosfet_gate_drive | `{"port_labels": true}` | [0, 0, 0, 4] | [0, 0, 0, 6] | worse | [0, 0, 0, 5] | [0, 0, 0, 5] | same | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| opamp_differentiator | `{"connection_aware_orient": true, "port_labels": true}` | [0, 0, 4, 4] | [0, 0, 4, 3] | better | [0, 0, 4, 5] | [0, 0, 4, 4] | better | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| opamp_inverter | `{"port_labels": true}` | [0, 0, 0, 2] | [0, 0, 0, 1] | better | [0, 0, 0, 2] | [0, 0, 0, 1] | better | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| opamp_summing | `{"port_labels": true}` | [0, 0, 4, 7] | [0, 0, 5, 6] | worse | [0, 0, 4, 5] | [0, 0, 5, 6] | worse | [0, 1, 0, 0, 0] | [0, 1, 0, 0, 0] | same |
| qspi_flash_bootsel | `{"decap_anchor": true}` | [0, 0, 16, 1] | [0, 0, 16, 2] | worse | [0, 0, 16, 1] | [0, 0, 16, 2] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| qspi_flash_quad | `{"connection_aware_orient": true, "decap_power_hop": true}` | [0, 0, 16, 2] | [0, 0, 16, 1] | better | [0, 0, 16, 2] | [0, 0, 16, 1] | better | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| rc_snubber | `{"port_labels": true}` | [0, 0, 0, 2] | [0, 0, 0, 3] | worse | [0, 0, 0, 2] | [0, 0, 0, 3] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| series_vref | `{}` | [0, 0, 3, 1] | [0, 0, 3, 2] | worse | [0, 0, 3, 1] | [0, 0, 3, 2] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| signal_bus_crossing | `{"connection_aware_orient": true, "coupled_mirror": true, "pin_anchor": true}` | [0, 0, 0, 6] | [0, 0, 0, 7] | worse | [0, 0, 0, 6] | [0, 0, 0, 5] | better | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| timer_555_pwm | `{"connection_aware_orient": true, "decap_power_hop": true, "label_outward_justify": true, "port_labels": true, "stat_fanout": true}` | [0, 0, 9, 9] | [0, 0, 13, 17] | worse | [0, 0, 9, 9] | [0, 0, 13, 17] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 1, 2] | worse |
| tps546c23 | `{"cap_caption_decrowd": true, "derake_body_ride": true, "label_eclipse_slides": true, "port_labels": true}` | [0, 0, 2, 34] | [0, 0, 3, 21] | worse | [0, 0, 2, 34] | [0, 1, 3, 22] | worse | [0, 0, 0, 0, 0] | [0, 1, 0, 0, 0] | worse |
| tps546c25 | `{"decap_anchor": true, "label_eclipse_slides": true}` | [0, 2, 9, 23] | [1, 1, 9, 39] | worse | [0, 2, 9, 23] | [1, 1, 9, 37] | worse | [0, 0, 0, 0, 0] | [1, 0, 0, 1, 1] | worse |
| tps56a37 | `{"decap_anchor": true, "label_outward_justify": true, "pin_anchor": true}` | [0, 0, 9, 12] | [0, 0, 10, 14] | worse | [0, 0, 9, 12] | [0, 0, 10, 14] | worse | [0, 0, 0, 0, 0] | [1, 0, 0, 0, 0] | worse |
| tps59124 | `{"derake_body_ride": true, "port_labels": true}` | [0, 0, 2, 54] | [0, 0, 5, 33] | worse | [0, 0, 2, 54] | [0, 0, 5, 33] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| tps61088 | `{"decap_anchor": true, "derake_body_ride": true, "port_labels": true}` | [0, 0, 2, 13] | [0, 0, 2, 16] | worse | [0, 0, 2, 13] | [0, 0, 2, 16] | worse | [1, 1, 0, 0, 0] | [2, 0, 0, 0, 0] | worse |
| tps61235 | `{"pin_anchor": true}` | [0, 0, 9, 14] | [0, 0, 9, 13] | better | [0, 0, 9, 14] | [0, 0, 9, 13] | better | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| tps65263 | `{}` | [0, 1, 4, 29] | [0, 0, 8, 23] | better | [0, 3, 4, 30] | [0, 0, 8, 23] | better | [0, 0, 0, 0, 0] | [1, 0, 0, 0, 0] | worse |
| tps7h4012 | `{"connection_aware_orient": true, "fb_divider": true, "pin_anchor": true, "port_labels": true}` | [0, 0, 3, 19] | [0, 0, 3, 23] | worse | [0, 0, 3, 19] | [0, 0, 3, 23] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| usb_front_end_c | `{"align_decaps": true, "decap_anchor": true}` | [0, 0, 31, 21] | [0, 0, 31, 25] | worse | [0, 0, 31, 21] | [0, 0, 31, 25] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |
| usb_front_end_micro | `{"port_labels": true}` | [0, 0, 8, 4] | [0, 0, 9, 7] | worse | [0, 0, 8, 5] | [0, 0, 9, 6] | worse | [0, 0, 0, 0, 0] | [0, 0, 0, 0, 0] | same |

corpus ship-lens totals (L,H,S,C): OFF [0, 4, 430, 614]  ON [10, 14, 433, 619]

Ship-lens "better" (12): `back_to_back_fet`, `i2c_bidir_ports`, `led_bank4`,
`lt3045`, `lt8640s`, `mcu_dec_bank`, `mcu_reset_supervisor`,
`opamp_differentiator`, `opamp_inverter`, `qspi_flash_quad`, `tps61235`,
`tps65263`. Only `tps65263` moves at the HARD tier; the other 11 are SOFT/cosmetic
shifts, and three of them (`back_to_back_fet`, `lt3045`, `tps65263`) buy the
cosmetic gain with a NEW overlay short in the wire-hygiene column (0→1).

### LETHAL/HARD movers, with kinds (ship frame)

| fixture | OFF (L,H) | ON (L,H) | what appeared |
|---|---|---|---|
| `ltm4644` | 0,0 | **5,9** | 5× `wire_through_body`; HARD: 2 `body_overlap`, 1 `body_over_foreign_pin`, 2 `annotation_over_foreign_body`, 3 `label_over_annotation`, 1 `dense_anchor_cluster` |
| `adp5052` | 0,0 | **1,0** | `inter_net_wire_crossing` (wire hygiene wtb 3→0, wob 3→0 — the star cleaned the body-rides and minted a crossing) |
| `lmr33630` | 0,0 | **1,0** | `inter_net_wire_crossing` (selector frame reads it as (0,0,0,4) "better" — the crossing is ship-frame only) |
| `max38641` | 0,0 | **1,0** | lethal |
| `mcu_decoupling_congestion` | 0,0 | **1,0** | lethal |
| `tps546c25` | 0,2 | **1,1** | a HARD traded for a LETHAL |
| `flasher_astable` | 0,0 | **0,2** | 2× `label_over_annotation` |
| `debug_header_cortex10` | 0,0 | **0,1** | HARD |
| `tps65263` | 0,1 | 0,0 | `dense_anchor_cluster` cleared — by sprawl (see renders); SOFT 4→8 |

Selector-frame-only HARD regressions on top of these: `indicator_not_anchored`
(0,0)→(0,1), `tps546c23` (0,0)→(0,1).

## 3. Does the star subsume `decap_anchor`? — 2×2 at the recorded combo

`d<decap>s<star>`; the recorded combo with `decap_anchor` removed is the base,
then the four combinations. Ship lens.

| fixture | recorded combo | d0s0 | d1s0 | d0s1 | d1s1 | star alone vs decap alone | star+decap vs decap alone |
|---|---|---|---|---|---|---|---|
| adp5052 | `{}` | [0, 0, 4, 33] | [1, 0, 4, 35] | [1, 0, 4, 35] | [1, 0, 4, 35] | same | same |
| bq25622 | `{"label_outward_justify": true}` | [0, 0, 11, 11] | [0, 0, 12, 13] | [0, 0, 12, 16] | [0, 0, 12, 13] | worse | same |
| dual_ldo_power_tree | `{"align_decaps": true, "cap_caption_decrowd": true, "decap_anchor": true}` | [0, 0, 0, 9] | [0, 0, 0, 9] | [0, 0, 0, 9] | [0, 0, 0, 10] | same | worse |
| four_sided_chip | `{"connection_aware_orient": true, "decap_power_hop": true, "port_labels": true}` | [0, 0, 0, 3] | [0, 0, 0, 3] | [0, 0, 0, 3] | [0, 0, 0, 2] | same | better |
| indicator_not_anchored | `{"decap_anchor": true, "port_labels": true, "power_avoid_wires": true, "power_glyph_avoid_pierce": true}` | [0, 0, 0, 4] | [0, 0, 0, 2] | [0, 0, 0, 4] | [0, 0, 0, 3] | worse | worse |
| lmr33630 | `{"connection_aware_orient": true, "pin_anchor": true}` | [0, 0, 0, 10] | [1, 0, 0, 8] | [1, 0, 0, 4] | [0, 0, 0, 6] | better | better |
| lt8640 | `{"decap_anchor": true, "lane_arbiter": true, "pin_anchor": true, "port_labels": true}` | [0, 1, 0, 12] | [0, 1, 0, 9] | [0, 2, 0, 8] | [0, 1, 0, 11] | worse | worse |
| mcu_decoupling_congestion | `{"derake_body_ride": true, "port_labels": true}` | [0, 0, 12, 18] | [1, 0, 12, 17] | [1, 0, 12, 17] | [1, 0, 12, 17] | same | same |
| mcu_quad_decoupling | `{"comb_planner": true, "port_labels": true}` | [0, 0, 0, 1] | [0, 0, 0, 1] | [0, 0, 0, 1] | [0, 0, 0, 1] | same | same |
| qspi_flash_bootsel | `{"decap_anchor": true}` | [0, 0, 16, 1] | [0, 0, 16, 1] | [0, 0, 16, 2] | [0, 0, 16, 2] | worse | worse |
| tps25810 | `{"decap_anchor": true, "label_outward_justify": true, "port_labels": true, "power_glyph_avoid_pierce": true}` | [1, 0, 12, 2] | [0, 0, 13, 2] | [1, 0, 12, 2] | [0, 0, 13, 2] | worse | same |
| tps546c25 | `{"decap_anchor": true, "label_eclipse_slides": true}` | [3, 4, 8, 21] | [0, 2, 9, 23] | [1, 1, 9, 39] | [1, 1, 9, 39] | worse | worse |
| tps56a37 | `{"decap_anchor": true, "label_outward_justify": true, "pin_anchor": true}` | [0, 0, 11, 13] | [0, 0, 9, 12] | [0, 0, 10, 10] | [0, 0, 10, 14] | worse | worse |
| tps61088 | `{"decap_anchor": true, "derake_body_ride": true, "port_labels": true}` | [0, 0, 2, 15] | [0, 0, 2, 13] | [0, 0, 2, 20] | [0, 0, 2, 16] | worse | worse |
| usb_front_end_c | `{"align_decaps": true, "decap_anchor": true}` | [0, 0, 31, 21] | [0, 0, 31, 21] | [0, 0, 31, 25] | [0, 0, 31, 25] | worse | worse |

**No.** On the 9 fixtures whose recorded combo carries `decap_anchor`
(`dual_ldo_power_tree`, `indicator_not_anchored`, `lt8640`, `qspi_flash_bootsel`,
`tps25810`, `tps546c25`, `tps56a37`, `tps61088`, `usb_front_end_c`) star-alone is
**worse than decap-alone on 8, same on 1** (`dual_ldo_power_tree`). Two of those
are load-bearing at the lethal/HARD tier: `tps25810` needs `decap_anchor` to
clear a LETHAL (d0 = (1,0,…), d1 = (0,0,…)) and the star does not
(d0s1 = (1,0,…)); on `tps546c25` decap-alone is (0,2,…) but star-alone is
(1,1,…) and adding decap on top of the star does nothing (d1s1 = d0s1) — the star
*overrides* the anchor there rather than replacing it. `decap_anchor` therefore
remains load-bearing under the star model; SR-827's premise that the star removes
the reason for the compensating heuristic is **not** borne out on the corpus.

One counter-example worth recording: `lmr33630` d1s1 = (0,0,0,6) beats both the
recorded combo (0,0,0,10) and every other cell — star+decap together clear the
star-alone LETHAL. That is one fixture, and a combination no selector currently
proposes.

## 4. Renders (ship frame, `renders/schematic/2026-09-06/827-hyperedge-star-ab/`)

* **`ltm4644`** (biggest mover). OFF: the four FB dividers R1–R4 stand as a tidy
  column at far left; each VOUTn cap sits beside its own pin. ON: R1–R4 are
  dragged into the *middle* of the multi-unit IC — R3 lands on the VIN1/VIN2
  unit's body, R4 hangs under it, and their wires cut straight through the
  GND/VIN unit bodies (the five `wire_through_body`); C2 is pulled onto the VOUT1
  label. Cause is structural: the star hub is the highest-pin-count member, which
  for every FB net is U1, so every divider is sprung toward the IC *centroid*
  regardless of which unit owns the pin — the chain at least kept it near its
  own chain neighbours.
* **`tps65263`** (the one HARD improver). OFF is a compact sheet with one
  `dense_anchor_cluster`. ON clears it by sprawl: the crop nearly doubles in
  height (638→1151 px at 150 dpi), U1 drops to the bottom-left, and the passives
  spread into a loose grid with a large empty band. This is the
  "serialize-clean but the layout sprawls" mirage `selection.py` documents for
  `mcu decap_anchor`; the honest-area objective would reject it.
* **`lmr33630`** (L 0→1). ON routes the BOOT net from C3 down and around beneath
  U1 and back up; the loop crosses the VOUT wire (`inter_net_wire_crossing`).
  C1 is pushed off to the top-left away from C2.

## 5. Recommendation

**Leave `net_hyperedge_star` OFF. Do not enroll.** The trade, stated:

* Default-ON is ruled out by 8 LETHAL/HARD regressions vs 1 improvement.
* A registry `Lever` with the standard strict `(lethal,HARD)`-drop improvement
  (the `fb_divider`/`multi_channel_repeat` shape) would be accepted on exactly
  one routine fixture, `tps65263`, whose win is a sprawl the honest-area
  objective exists to reject — and accepting it changes that fixture's recorded
  combo and canonical golden, which is a registry-tier lock re-record for one
  dubious win. A rescue-ladder rung has no defect KIND to key on (the star is
  placement-wide, not kind-matched). Neither buys anything the corpus wants.
* The star model is *not* wrong as a model — a net has no linear order — but its
  hub rule ("highest pin count") is the wrong hub for multi-unit ICs and for any
  net where the IC is not the thing the passive should hug. If this is picked up
  again, the next experiment is a hub that is the pin's OWN unit (or a virtual
  per-net centroid node, the issue's own first proposal), measured on `ltm4644`
  and `adp5052` first; the corpus sweep here (`scratchpad/ab_827_star.py`, ~34 min wall on a loaded box)
  is the ruler to reuse.
* `decap_anchor` stays as is: it is load-bearing on `tps25810`/`tps546c25` with
  or without the star.

Acceptance status on the issue: (a) re-measured — `decap_anchor` still
load-bearing; (b) per-fixture side-by-side — this file; (c) "no fixture regresses
lethal/HARD" — **fails**, 8 fixtures.

## Raw artifacts (untracked, in the worktree)

* `kicad_mcp/scratchpad/ab_827_star_rows.jsonl` — 101 star rows + 15 grid rows
  (`mode` field), each with both lenses + hygiene per arm.
* `kicad_mcp/scratchpad/ab_827_star.py` (sweep, resumable, `AB_MODE=star|grid`),
  `analyze_827.py`, `probe_827_kinds.py`, `render_827.py`, `check_827_reach.py`.
* `kicad_mcp/scratchpad/ab_827_star.log`, `ab_827_phase2.log`.
