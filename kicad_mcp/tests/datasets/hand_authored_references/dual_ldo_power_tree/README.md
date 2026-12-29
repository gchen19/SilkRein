# dual_ldo_power_tree — cascaded LDOs + cluster-to-cluster handoff

## Circuit

Two-stage power tree: **5 V → U1 → 3.3 V → U2 → 1.8 V**.

**`vdd_3v3` cluster** (4 parts):
- **U1** — MCP1700-3.3 LDO.
- **C1** — 10 µF bulk cap on 5 V input.
- **C2** — 1 µF bypass on 5 V input.
- **C3** — 1 µF bypass on 3.3 V output.

**`vdd_1v8` cluster** (4 parts):
- **U2** — MCP1700-1.8 LDO.
- **C4** — 1 µF bypass on 3.3 V input (shares the rail with C3 in
  `vdd_3v3`).
- **C5** — 1 µF bypass on 1.8 V output.
- **C6** — 100 nF high-frequency bypass on 1.8 V.

Four nets: `VIN_5V`, `VDD_3V3` (cross-cluster), `VDD_1V8`, `GND`.

## What this fixture exercises

The **multi-cluster cross-net** problem — `VDD_3V3` is the
output of U1 (in `vdd_3v3`) and the input of U2 (in `vdd_1v8`).
That's a net with members in two different clusters. Per the
cluster-architecture design rule, inter-cluster nets become
labels at each cluster's perimeter. The reference encodes the
visual convention:

- `vdd_3v3` cluster on the LEFT.
- `vdd_1v8` cluster on the RIGHT.
- `VDD_3V3` label exits `vdd_3v3` on its EAST edge near U1's VOUT
  pin.
- `VDD_3V3` label enters `vdd_1v8` on its WEST edge near U2's VIN
  pin.
- The two cluster bboxes **DO NOT overlap** —
  `CLUSTER_BBOX_OVERLAP` would be a HARD violation.
- `GND` is the shared low — power symbols on each cap point down.

This is the simplest test case for cluster-perimeter ports
(Seam D in `project_cluster_real_estate`). Once the placer
correctly emits `VDD_3V3` as a label at each cluster's perimeter,
the autoplacer can refine port-edge positions to align between
the two clusters (`VDD_3V3` exiting `vdd_3v3` at y=Y on its east
edge enters `vdd_1v8` at y=Y on its west edge → straight wire
across the inter-cluster gap, no detour).

## What the hand-polished reference asserts

1. **Two distinct cluster rectangles, side by side.** No overlap.
2. **U1 and U2 oriented the same way** (typically VIN on top, GND
   on bottom, VOUT on bottom — or whichever orientation makes
   wires shortest).
3. **Caps grouped by rail:**
   - `vdd_3v3`: C1 + C2 on the VIN_5V side of U1; C3 on the
     VDD_3V3 side.
   - `vdd_1v8`: C4 on the VDD_3V3 side of U2; C5 + C6 on the
     VDD_1V8 side.
4. **VIN_5V label on the left edge** of `vdd_3v3` (signal entering
   from outside the schematic).
5. **VDD_1V8 label on the right edge** of `vdd_1v8` (signal
   leaving).
6. **VDD_3V3 labels** at the same Y on both cluster edges so a
   straight horizontal label-pair reads as continuous.

## What the autoplacer needs to learn

- Recognise that two clusters share a net → place them adjacent
  (the labelled handoff is short, visually obvious).
- The per-cluster decoupler-vs-pin-side convention (already
  tested in `bq25622_charger`, repeated here in a simpler form).
- Multi-cluster placement respects `CLUSTER_BBOX_OVERLAP` —
  growing one cluster east must not push into the other.

## Files

- `spec.json` — circuit definition, with KiCad's own symbols for the two
  LDOs (`Regulator_Linear:MCP1700x-330xxTT` / `-180xxTT`) since #366. The
  sheets below were drawn before that, with the LDOs on 3-pin header strips;
  the spec as it was then is `../../strip_symbols_366/dual_ldo_power_tree.spec.json`.
- `initial.kicad_sch` + `initial.kicad_pro` — placer-driven
  starting point.
- `hand_wired.kicad_sch` + `hand_wired.kicad_pro` — hand-polished
  target. Seeded as a copy of `initial.kicad_sch`; edit in KiCad
  and save in place.
