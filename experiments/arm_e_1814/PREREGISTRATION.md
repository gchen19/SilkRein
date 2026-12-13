# SR-1814 — pre-registration: arm E on the sealed SR-1777 TEST set (schematic only)

Committed **before any TEST arm E run and before any TEST verdict**. Pilots ran on
2 DEV fixtures only (`runs/pilot/`), and their learnings are frozen into the prompt.

## Question
When an agent decides every part's pose through the spec's `draw` surface and the
MCP does the emission (arm E of SR-1792/SR-1810), do blind judges prefer the resulting
schematic over the default emit? How close does it come to the designer's original,
and what does it cost?

## Fixtures
The 29 TEST fixtures in `../sealed_large_1777/sealed.json`, specs unchanged:

| fixture | parts | spec sha256 |
|---|---|---|
| cm5_minima_3_pcie_m2_sheet | 19 | `0ff3a78a3f92` |
| cm5_minima_3_root_sheet | 20 | `a9715f60b56b` |
| cm5_minima_3_usb_sheet | 9 | `62d261aa0057` |
| jetson_agx_thor_baseboard_csi_blk0 | 15 | `626526db408a` |
| jetson_agx_thor_baseboard_dcdc_blk0 | 40 | `04536bc8e703` |
| jetson_agx_thor_baseboard_dcdc_blk9 | 22 | `c66a32cdd0ec` |
| jetson_agx_thor_baseboard_som_io2_blk0 | 14 | `0b01fcce67d7` |
| jetson_agx_thor_baseboard_usb_hub_blk0 | 23 | `cd29a7a960cf` |
| one_air_max_root_blk0 | 20 | `4347588380d5` |
| one_air_max_root_blk2 | 24 | `e3413fc94665` |
| one_air_max_root_blk4 | 17 | `aeb4813e2962` |
| one_air_max_root_blk6 | 10 | `882b83316c62` |
| one_air_max_solar_module_blk2 | 24 | `00a145be79a2` |
| royalblue54l_feather_debugger_sheet | 29 | `9e451d581761` |
| royalblue54l_feather_npm1300_sheet | 13 | `b9fb3ee29953` |
| royalblue54l_feather_nrf54l15_sheet | 20 | `00110b4b2d53` |
| solar_charger_charge_and_usb_pd_blk0 | 36 | `5aa5b6d2fa3c` |
| solar_charger_charge_and_usb_pd_blk1 | 14 | `a43991c555c3` |
| solar_charger_mcu_touch_display_gdey0213b74_t11_blk0 | 20 | `12a5b704efdf` |
| solar_charger_mcu_touch_display_gdey0213b74_t11_blk2 | 15 | `c4c807574f45` |
| stickhub_root_blk0 | 17 | `6ac3f19c9aaf` |
| stickhub_root_blk1 | 9 | `c381b9b7454f` |
| stickhub_root_blk4 | 21 | `c380d5192a57` |
| stickhub_root_blk5 | 14 | `7f0d53d894c2` |
| tinytapeout_demo_root_blk3 | 10 | `30143c19ed61` |
| tinytapeout_demo_root_blk5 | 31 | `73eec149c0fb` |
| tinytapeout_demo_root_blk6 | 9 | `60d7f275bab1` |
| video_modul_sheet | 39 | `499fec074e50` |
| vme_wren_ddr4_ps_blk1 | 24 | `8a92bb8a518f` |

## Arms
- **E** — one fresh `general-purpose` agent per fixture, prompted with
  `prompts/arm_E_sch.md` (frozen at this commit). Budget: 45 min for ≤ 20 parts,
  75 min above that. It builds through `check.py` (`build_sch`, `engine="sch_gd"`,
  one deterministic pass). Its output counts only if `verify_e.py` confirms it:
  - unchanged parts and nets;
  - kicad-cli netlist partitions equal to the ORIGINAL spec.

  If E fails verification or produces nothing, it **loses** that pair.
- **R** — default `build_sch` (bare call, auto lever selection) on this commit,
  6 h timeout (`../sealed_large_1777/data/arm_R_test.jsonl`). If R fails or
  times out, the pair is dropped and reported.
- **H** — the designer's original drawing (`reference.py` crop at 120 DPI).
  Limitation: H's crop edges and the original's styling can reveal it, so H
  comparisons are secondary.

## Judging
- **Construction:** `build_judging.py` (seed 1814) builds an E–R, E–H and R–H pair
  per fixture. Sides are seeded-random and arms are never named. Batches hold at
  most 36 images, including 2 **jittered** identical R–R controls per batch
  (re-rendered at a different DPI, then padded).
- **Judges:** 3 fresh `general-purpose` judges per batch. J2 sees the side-swapped
  images. The prompt is SR-1810's `prompts/judge_schematic.md` verbatim, plus paths.
- **Verdict:** majority of 3; no majority counts as a tie.

## Analysis (`analyze.py`, committed here)
- **Primary:** E preferred over R. One-sided exact sign test on decided pairs
  (ties excluded), **α = 0.05**. SUPPORTED only if p < 0.05 AND the control
  false-preference rate ≤ 25 %.
- **Secondary (report only, two-sided):** E vs H, and R vs H.
- **Cost:** subagent tokens, wall time and build iterations per E fixture.

## Pilot evidence (DEV, not part of the test)

| fixture | parts | parity | ERC errors | tokens | wall |
|---|---|---|---|---|---|
| vme_wren_power_supply_3_blk0 | 11 | 7/7 | 0 | 218 k | 27 min |
| vme_wren_power_supply_2_sheet | 40 | 23/23 | 2 `pin_to_pin` (in the spec itself) | 243 k | 59 min |

The pilots' tool friction is recorded in each `notes.md` and on SR-1814.
