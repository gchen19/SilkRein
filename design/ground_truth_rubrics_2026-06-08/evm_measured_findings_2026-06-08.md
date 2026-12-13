# EVM layer artwork — measured ground-truth findings

Rendered from the three uploaded EVM User's Guides (`evm_user_guides/`, 250 dpi);
crops/zooms in `evm_user_guides/renders/`. These are TI's reference layouts — the
calibration source for the rubric thresholds.

**Precision caveat.** The UG layer figures are page-thumbnails with **no scale bar**.
Via-field *presence*, *count*, *array shape*, and *relative pitch* are readable;
absolute mm pitch is approximate (anchor it to a known feature — the WQFN body, the
0402/0603 cap length — or pull the Gerbers via E2E for exact values). Counts below
are read off the raster and marked ~.

---

## BQ25622EVM (BMS050) — 4-layer, the richest reference

Layers confirmed: **Top / Internal Layer 1 / Internal Layer 2 / Bottom** (Fig 4-1..4-4)
= the datasheet's F / In1 PGND / In2 / B stack. **Confirms the 4-layer target.**

What the copper shows (Internal Layer 2 + Bottom crops, `bq_in2_full.png`,
`bq_bottom_full.png`):

- **Under-IC PGND via field: PRESENT.** A dense cluster of small vias at/around the
  IC exposed pad on the inner plane — the primary return + thermal path the emitter
  doesn't yet generate. ~12–20 vias in the immediate IC pad region.
- **Per-cap return vias = arrays, not singles.** Multiple regular via grids at the
  power caps: a ~5×4 (~20-via) array and a ~4×4 array on the output/SYS side, more
  3×3–4×4 clusters at the bulk caps on the bottom layer. **Directly supports E4
  (multi-via returns) and refutes the current one-via-per-cap emitter.**
- **Plane stitching = uniform field.** The whole inner/bottom plane carries a regular
  background grid of evenly-spaced stitching vias (constant pitch across the board),
  plus a perimeter ring — i.e. the PGND planes are stitched everywhere, not just at
  caps. This is the `plane_stitch_pgnd` check's ground truth.
- **BTST/components on the back.** D1, R3, C11, C5 sit on the Bottom layer near the
  IC — confirms datasheet §11 pt6 (BTST cap opposite side).

Rubric values to set (`bq25622.json`, mark `evm`):
`under_ic_via_field.via_field_count_min` ≈ 12 (diagnostic; gate stays on return R);
`per_cap_return_vias.return_vias_per_cap_min` = 2 is **conservative** — the EVM uses
4–20 on power caps, so 2 is a floor, not the EVM target;
`plane_stitch_pgnd` = "uniform field present + perimeter ring."

## TPS25810EVM-745 — 2-layer

Layers: **Top / Bottom**, both GND-poured (Fig 16/17). 2-layer reference — so the
"thermal pad → inner plane" check **degrades to Top pad → Bottom GND pour vias**, as
the rubric anticipated.

- **Thermal-pad via field: PRESENT.** The IC exposed pad shows an internal via grid
  (~4×4 dots) tying it to the bottom GND plane (`tps25810evm-14.png`, center). Sets
  `thermal_pad_stitch.via_field_count_min` ≈ 9–16 (EVM shows ~16).
- **Wide IN/OUT pour + short bypass loop** to the Type-C connector — confirms the
  ampacity-width and input-loop checks.
- 2-layer GND plane (bottom) confirmed — `gnd_plane_present`.

## TPS61236EVM-676 (evaluates TPS61235) — 2-layer

Top layer: inductor L1, input C2/C4, and the **output cap bank C6–C13 in a row
between SW and VOUT, all on the top layer beside the IC** (`tps61236evm-06.png`) —
confirms §11.1 output-side hot loop + "output caps on the same layer as the IC."

- **Bottom = GND plane stitched by vias**, but **modestly**: two small via clusters
  (~3×3 and a short row), not BQ's dense field. Ground truth that the boost
  reference's stitch is light — set `pgnd_stitch_count_min` low (~4–9) and note the
  EVM is **2-layer**, so the boost recipe's 4-layer In1/In2 PGND stack is *more*
  aggressive than this reference (a deliberate upgrade, not a fidelity miss).
- Control nets (FB/EN/CC, R1–R4) grouped at the bottom edge away from SW — confirms
  the SW↔victim keep-out.

---

## Net effect on the rubrics

- **Confirmed as real, not aspirational:** under-IC via field (BQ), multi-via cap
  returns (BQ, 4–20/cap), uniform plane stitching (BQ), output-side hot loop on the
  IC layer (TPS61235), thermal-pad via array (TPS25810), 4-layer BQ stack.
- **Threshold direction:** the per-cap via *minimum* of 2 is conservative vs the EVM
  (it uses many more) — keep 2 as the gate floor but record the EVM counts as the
  "good" target.
- **Still needs Gerbers for exact mm:** stitch pitch and trace widths — measurable
  only approximately off these thumbnails. E2E-request the Gerbers if a hard mm gate
  is wanted; otherwise anchor pitch to the WQFN body size already in the footprint.
