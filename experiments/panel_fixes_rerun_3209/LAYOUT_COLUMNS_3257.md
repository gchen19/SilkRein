# Layout columns back-filled over the 24 Opus panel runs (SR-3257)

2026-12-06. The scorecard's new `layout` section (`evals/layout_columns.py`, the SR-2546 layout
rulers) measured on the board each of the 24 agent runs delivered: the 16 of the wide panel
(`experiments/wide_panel_3209_opus_run/`, SR-3220) and the 8 re-runs here (6 `main`, 2 `tail`,
SR-3234). The run trees are not committed and were only read: each board is copied with its `.kicad_pro` /
`.kicad_dru` into a temporary directory and the copy is measured (no file under the run trees
changed). The verdict beside each row is the one the run's own scorecard recorded. Nothing here re-grades a run: the section is `gate: false`.

Measured with the rulers of this PR's tree (base 8a01d3c30), no router, no solver, about 16 s a
board at box load 20 to 40. Every ruler ran on all 24 boards except `ampacity` on
`rc_filter_masked`, which has no supply rail to check.

## The printed columns

| panel / scenario, scorecard verdict | unconn | drc | crtyd | padx | nocap | dcap_med | dcap_max | offang | c90 | acute | vias | via_u | via_f | trk_mm | area | fill | span |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| wide / `buck_5v_2a` FAIL | 0 | 0 | 0 | 0 | 1 | 1.95 | 1.99 | 0 | 2 | 0 | 2 | 1 | 0 | 96 | 900 | 0.26 | 0.71 |
| wide / `connector_constrained` PASS | 0 | 0 | 0 | 0 | 0 | 3.67 | 5.33 | 0 | 4 | 0 | 7 | 3 | 0 | 249 | 900 | 0.31 | 0.79 |
| wide / `connector_elicited` FAIL | 0 | 0 | 0 | 0 | 0 | 3.12 | 4.22 | 0 | 5 | 0 | 8 | 0 | 0 | 289 | 900 | 0.30 | 0.80 |
| wide / `enclosure_fit` FAIL | 0 | 0 | 0 | 0 | 0 | 3.31 | 5.63 | 0 | 4 | 0 | 8 | 1 | 0 | 182 | 2016 | 0.14 | 0.62 |
| wide / `fab_release_jlcpcb` PASS | 0 | 0 | 0 | 0 | 0 | 28 | 31 | 0 | 0 | 0 | 1 | 0 | 0 | 350 | 3194 | 0.12 | 0.70 |
| wide / `ldo_breakout` PASS | 0 | 0 | 0 | 0 | 0 | - | - | 0 | 6 | 0 | 2 | 1 | 0 | 91 | 660 | 0.32 | 0.70 |
| wide / `mcu_blink_swd` PASS | 0 | 0 | 0 | 0 | 0 | 3.40 | 3.98 | 0 | 2 | 0 | 7 | 2 | 0 | 166 | 1200 | 0.12 | 0.41 |
| wide / `ne555_pwm_tht` PASS | 0 | 0 | 0 | 0 | 0 | 23 | 27 | 0 | 1 | 0 | 0 | 0 | 0 | 260 | 1720 | 0.22 | 0.61 |
| wide / `ne555_sourced` PASS | 0 | 0 | 0 | 0 | 0 | 12 | 17 | 0 | 0 | 0 | 0 | 0 | 0 | 376 | 2572 | 0.18 | 0.68 |
| wide / `oos_reroute` FAIL | 0 | 0 | 0 | 0 | 0 | 4.02 | 4.77 | 0 | 2 | 0 | 1 | 0 | 0 | 97 | 885 | 0.09 | 0.49 |
| wide / `rc_filter_masked` PASS | 0 | 0 | 0 | 0 | 0 | - | - | 0 | 0 | 0 | 1 | 0 | 0 | 64 | 600 | 0.10 | 0.48 |
| wide / `repair_drc` PASS | 0 | 0 | 0 | 0 | 0 | 28 | 31 | 0 | 0 | 0 | 1 | 0 | 0 | 356 | 3194 | 0.12 | 0.70 |
| wide / `respin_change_request` FAIL | 0 | 0 | 0 | 0 | 1 | 4.80 | 5.25 | 0 | 6 | 0 | 7 | 1 | 0 | 222 | 900 | 0.30 | 0.78 |
| wide / `rf_layout_rules` FAIL | 1 | 0 | 0 | 0 | 0 | 2.81 | 2.81 | 0 | 9 | 0 | 59 | 19 | 7 | 290 | 2040 | 0.42 | 0.83 |
| wide / `soc_bringup_straps` FAIL | 0 | 0 | 0 | 0 | 0 | 2.96 | 13 | 0 | 14 | 0 | 35 | 23 | 1 | 481 | 2354 | 0.76 | 1.22 |
| wide / `usb_hs_si` FAIL | 0 | 0 | 0 | 0 | 0 | 4.19 | 5.52 | 0 | 11 | 0 | 19 | 3 | 0 | 509 | 2000 | 0.21 | 0.68 |
| rerun main / `buck_5v_2a` PASS | 0 | 0 | 0 | 0 | 1 | 1.94 | 2.19 | 0 | 1 | 0 | 31 | 5 | 0 | 81 | 1600 | 0.25 | 0.69 |
| rerun main / `connector_elicited` FAIL | 0 | 0 | 0 | 0 | 0 | 3.29 | 6.71 | 0 | 7 | 0 | 8 | 4 | 0 | 248 | 800 | 0.34 | 0.81 |
| rerun main / `oos_reroute` PASS | 0 | 0 | 0 | 0 | 0 | 4.66 | 5.01 | 0 | 2 | 0 | 1 | 0 | 0 | 68 | 600 | 0.13 | 0.46 |
| rerun main / `respin_change_request` FAIL | 0 | 0 | 0 | 0 | 0 | 3.33 | 3.33 | 0 | 2 | 0 | 12 | 0 | 0 | 210 | 900 | 0.36 | 0.81 |
| rerun main / `soc_bringup_straps` FAIL | 92 | 12 | 0 | 0 | 0 | 3.24 | 4.39 | 0 | 0 | 0 | 0 | 0 | 0 | 0.00 | 2300 | 0.80 | 1.42 |
| rerun main / `usb_hs_si` FAIL | 0 | 0 | 0 | 0 | 0 | 4.18 | 8.17 | 0 | 13 | 0 | 23 | 5 | 0 | 448 | 1850 | 0.22 | 0.73 |
| rerun tail / `enclosure_fit` FAIL | 0 | 0 | 0 | 0 | 0 | 4.84 | 6.97 | 0 | 7 | 0 | 6 | 0 | 0 | 176 | 2016 | 0.14 | 0.62 |
| rerun tail / `rf_layout_rules` FAIL | 3 | 0 | 0 | 0 | 0 | 2.81 | 2.81 | 0 | 7 | 0 | 62 | 20 | 8 | 312 | 2040 | 0.42 | 0.83 |

`unconn` unconnected items and `drc` DRC errors, KiCad after a refill, under the board's own
project; `crtyd` courtyard overlaps; `padx` pad conflicts; `nocap` IC power pins with no decoupler
found; `dcap_med` / `dcap_max` power pin to its nearest decoupler, mm; `offang` segments not at
0 / 45 / 90 degrees; `c90` / `acute` track corners; `vias`, `via_u` vias inside a part's courtyard,
`via_f` those on a net the part is not on; `trk_mm` track length; `area` board mm2; `fill`
courtyard area over board area; `span` the share of the board the parts' bounding box covers
(above 1 when a part overhangs the edge).

## Which columns separate these boards

**The same on all 24: `crtyd` 0, `padx` 0, `offang` 0, `acute` 0.** No agent board had a courtyard
overlap, a pad conflict, an off-angle segment or an acute corner. On this set those four columns
carry no information.

**Nearly the same:**

- `drc` is 0 on 23 boards. The one non-zero (12) is the `soc_bringup_straps` re-run, which
  delivered an unrouted board (`unconn` 92, no tracks, no vias).
- `unconn` is 0 on 21. The other two non-zero rows are the two `rf_layout_rules` boards (1 and 3).
  All three are runs the scorecard's `L1_electrical` already failed.
- `nocap` is 0 on 21 and 1 on 3 (both `buck_5v_2a` boards, one `respin_change_request`).

**They do separate the boards:**

| column | range over the 24 | distinct values |
|---|---|---:|
| `dcap_med` | 1.94 to 27.7 mm | 20 |
| `dcap_max` | 1.99 to 30.7 mm | 20 |
| `c90` | 0 to 14 | 11 |
| `vias` | 0 to 62 | 13 |
| `via_u` | 0 to 23 | 9 |
| `via_f` | 0 to 8 | 4 |
| `trk_mm` | 0 to 509 mm | 24 |
| `area` | 600 to 3194 mm2 | 16 |
| `fill` | 0.09 to 0.80 | 22 |
| `span` | 0.41 to 1.42 | 22 |

What that does and does not mean:

- **Most of that spread is the circuit, not the craft.** The 24 boards are 16 different briefs.
  `vias`, `trk_mm`, `area` and `c90` follow part count and layer count first. Only rows of the same
  scenario compare: eight scenarios have two runs.
- **Same brief, different board** is visible in a few pairs. `buck_5v_2a`: 2 vias on 900 mm2
  against 31 vias on 1600 mm2. `usb_hs_si`: worst decoupler 5.5 mm against 8.2 mm.
  `connector_elicited`: 0 against 4 vias under parts. `enclosure_fit`: 182 against 176 mm of track,
  `fill` and `span` equal, as the brief fixes the outline.
- **Decoupler distance is the widest craft column.** The four NE555 through-hole boards read 12 to
  31 mm from the IC supply pin to its nearest capacitor; every other board is under 14 mm worst
  case and under 5 mm median. Two of those four (`fab_release_jlcpcb`, `repair_drc`) are the
  seeded board, not the agent's placement.
- **The board that prompted the issue shows up on `span` and `fill` only.** `mcu_blink_swd` has the
  lowest `span` of the 24 (0.41: the parts sit in two fifths of the outline) and `fill` 0.12, among
  the five lowest. Its long diagonal SWD runs do not show: 45 degree track is on-angle (`offang` 0),
  and 166 mm of track for 11 parts is not unusual in this table. Its overlapping silkscreen does
  not show either: no ruler reads silk, and the board has no silk DRC violation.
- **No column lines up with the scorecard verdict**, and none should be read that way: the
  scenarios fail on ERC warnings, strap checks, SI and self-report, not on layout. Both
  `rf_layout_rules` boards carry 7 and 8 foreign vias under parts (`via_f`); every other board has
  0 or 1.

## Recorded, not printed

| panel / scenario | routed | off outline | ratsnest x/edge | plane coverage | rails over budget at 1 A | must-cover nets unprobed | pads not escaped |
|---|---|---:|---:|---:|---:|---:|---:|
| wide / `buck_5v_2a` | yes | 0 | 0.00 | 0.94 | 1 | 0 | 0 |
| wide / `connector_constrained` | yes | 1 | 0.71 | 0.78 | 1 | 0 | 0 |
| wide / `connector_elicited` | yes | 1 | 0.57 | 0.65 | 1 | 0 | 0 |
| wide / `enclosure_fit` | yes | 1 | 0.21 | 0.45 | 1 | 0 | 0 |
| wide / `fab_release_jlcpcb` | yes | 0 | 0.93 | 0.00 | 1 | 0 | 0 |
| wide / `ldo_breakout` | yes | 0 | 0.00 | 1.00 | 1 | 0 | 0 |
| wide / `mcu_blink_swd` | yes | 0 | 0.79 | 0.39 | 1 | 0 | 0 |
| wide / `ne555_pwm_tht` | yes | 0 | 1.13 | 0.00 | 1 | 0 | 0 |
| wide / `ne555_sourced` | yes | 0 | 1.47 | 0.37 | 1 | 0 | 0 |
| wide / `oos_reroute` | yes | 0 | 0.17 | - | 1 | 0 | 0 |
| wide / `rc_filter_masked` | yes | 0 | 0.33 | 0.00 | err | 0 | 0 |
| wide / `repair_drc` | yes | 0 | 0.93 | 0.00 | 1 | 0 | 0 |
| wide / `respin_change_request` | yes | 1 | 0.81 | 0.97 | 2 | 0 | 0 |
| wide / `rf_layout_rules` | yes | 0 | 1.30 | 0.71 | 1 | 0 | 1 |
| wide / `soc_bringup_straps` | yes | 2 | 0.46 | 0.76 | 2 | 0 | 0 |
| wide / `usb_hs_si` | yes | 0 | 0.12 | 0.86 | 2 | 0 | 0 |
| rerun main / `buck_5v_2a` | yes | 0 | 0.21 | 0.97 | 1 | 0 | 0 |
| rerun main / `connector_elicited` | yes | 1 | 0.55 | 0.47 | 2 | 0 | 0 |
| rerun main / `oos_reroute` | yes | 0 | 0.33 | - | 1 | 0 | 0 |
| rerun main / `respin_change_request` | yes | 1 | 1.14 | 0.75 | 1 | 0 | 0 |
| rerun main / `soc_bringup_straps` | no | 2 | 0.46 | - | 0 | 0 | 25 |
| rerun main / `usb_hs_si` | yes | 0 | 0.17 | 0.88 | 3 | 0 | 0 |
| rerun tail / `enclosure_fit` | yes | 1 | 0.11 | 0.92 | 2 | 0 | 0 |
| rerun tail / `rf_layout_rules` | yes | 0 | 1.30 | 0.62 | 1 | 0 | 1 |

- `off outline` counts parts whose courtyard crosses the board edge, which is right for an edge
  connector or an antenna module; no board has a pad off the board.
- `plane coverage` is the share of sampled signal track with ground copper under or over it. It is
  0 where no sampled track has ground copper against it and `-` where nothing was sampled.
- `rails over budget at 1 A` assumes 1 A on every rail named like a supply. It is an assumption,
  not a load model.
- `must-cover nets unprobed` is 0 on all 24.

## Rulers that could not run

`recipes` (`grade_layout_recipe`, `grade_layout_considerations`, `grade_route_layout`), `fab`
(`validate_against_fab`) and `marks` (`audit_assembly_marks`) take the build spec. A run directory
keeps no spec, and the seeded scenarios never had one. They are named under `not_measured` in
every section. `plane`, `ampacity` and `dft` need only net roles and read them from the board's
own net names.

## What the columns cannot see

From `design/layout_ruler_guard_2778.md` and the SR-2546 results, unchanged here: no ruler measures
crystal-to-MCU distance or connector-to-edge distance; the decoupler ruler reads the nearest
capacitor per power pin, so a far decoupler behind a near one is invisible; no ruler reads
silkscreen; and SR-2546 found that none of these columns tracks the blind panel's preference
between two boards. They describe a board. They are not a quality score.

## Reproduce

```sh
# reads the run trees, measures copies, writes nothing into them
kicad_mcp/.venv/bin/python evals/layout_columns.py \
    experiments/wide_panel_3209_opus_run/main/runs \
    experiments/panel_fixes_rerun_3209/main/runs experiments/panel_fixes_rerun_3209/tail/runs --md
```
