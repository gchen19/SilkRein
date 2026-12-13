# Arm C — afe4ch (agent driving the kicad_mcp tools)

## Final numbers (root files: afe4ch.kicad_pro / .kicad_sch / .kicad_pcb)
- ERC (`kicad-cli sch erc --severity-all`): 0 errors, 0 warnings (erc.json).
- DRC (`kicad-cli pcb drc --schematic-parity --refill-zones --severity-all`): 0 errors;
  12 `silk_overlap` warnings (value/ref text); **0 unconnected**.
- Schematic parity: 0 net conflicts, 0 missing/extra footprints; 42
  `footprint_symbol_field_mismatch` warnings, all "Missing symbol field 'Subsystem' in footprint".
  These come from the `subsystem` layout hints I added: the emitter writes them as a symbol
  field but not onto the footprint.
- Routing: `route_serial.py … best` picked Freerouting (0 unconnected, 0 DRC errors, 32 vias,
  618 mm of track). KRT was also clean but longer (54 vias, 769 mm). krt_then_fr was skipped
  (FR 2.2.4). Board is 66 x 40 mm, 2 layers, with a solid GND pour on B.Cu.
- Schematic legibility (score_schematic, eyeball lens): (lethal, hard, soft, cosmetic) = (1, 6, 9, 15).
  The baseline build was (2, 18, 7, 37). All 7 remaining lethal/hard items are at the J2 HOST
  connector: its SDA/SCL/ALERT global labels sit over the connector strip and pin numbers, and a
  GND glyph touches the SDA label.

## Time
About 2.5 h of agent work. The run was **interrupted by an API rate limit** (roughly 00:55–01:50)
and then resumed from the files on disk. The board spent about 45 min queued behind another arm's
route on the shared Freerouting lock; the route itself took 81 s.

## What I did and what each step changed
Spec copy edits (parts, symbols, footprints, values and pin→net connections are unchanged):
1. **U1 split into 5 per-unit entries** (`unit` 1–5, same ref, symbol and footprint). Required:
   `build_project` refuses the flat multi-unit form with MultiUnitEmissionError (the stacked units
   would fuse nets).
2. Baseline (b0): ERC-clean but hard to read. It was one "subsystem_0" frame; the op-amp motif
   fired per unit, but the channels were scattered, the ADC anti-alias RCs were crammed onto U2,
   and the D2 clamp's wire ran through the op-amp body. Score (2, 18, 7, 37).
3. `place` of U1 units relative to each other: **declined** by the op-amp recognizer gate. With
   `override:true` the build **refused** with 3 net-merge shorts (strict_net_merge caught it).
4. `subsystem` hints (CH1–CH4 / ADC / POWER / INPUT) gave labelled per-channel frames, a big
   readability win. Adding `decouples` for C9 → U1 was refused because multi-unit targets are
   not supported.
5. Draw poses, all accepted:
   - per channel, a chain off the op-amp output: `series R4 → shunt_down C2 → label`, with override.
     This keeps the anti-alias RC in the channel and turns ADCn into a label into the ADC block.
   - per channel, `place` of the BAT54S clamp above the unit, `align` COM on IN+.
   - POWER compaction: R17 placed right of U3, D1 below R17 (rot 90, aligned).
   - J1 placed below U2.
6. Lever pin `sch_gd_levers={"interior_pin_labels": true}` was the single biggest score win:
   (0, 20, 16, 29) → (0, 4, 12, 23) on the same spec.
7. Block packing was the main fight. The packer tiles blocks before Layer-2 poses grow them, so
   frames overlapped (`cluster_bbox_overlap`), and small spec changes reshuffled the whole sheet.
   About 12 subsystem-assignment and pose variants later, U1#u5+C9 → POWER and J1 → ADC gave a
   sheet with no frame overlaps (b32).
8. `single_sheet_global_labels=True` removed all 71 parity net-name conflicts (`/NET` and
   `Net-(…)` names). The cost was 2 extra HARD items at J2. Accepted: final = b36.
9. The lever-budget search (`lever_budget_seconds=1400`, run on the plain spec) took 37 min and
   picked only `joint_power_annotation`. Not used in the final.

PCB:
- `place_board` cascade and global, with and without `subsystem`/`region` constraints (p_*,
  p2_*, p3_*): scattered clusters, overlapping courtyards inside regions, parts on the edges.
  Not usable.
- Final: a fully specified `afe4ch.constraints.json` sidecar (every ref locked at x/y/rot) read
  by `build_project(place_board=True)`. Signal flows left to right:
  J1 → input R/C/clamp column → U1 with its feedback pairs → anti-alias RC column → U2 → J2.
  LDO sits top-right, LED bottom-right. `generate_pours` (GND on B.Cu, `pour_thermal=False`) was
  DRC-clean before routing (0 courtyard issues). Freerouting then closed all 88 unconnected items.

## Tools that helped
- `build_project` + `score_schematic(lens="eyeball")` + `render_schematic(crop=True)`: a fast,
  honest loop. The strict gates refused real shorts instead of shipping them.
- `spec["draw"]` chains and `place` (poses accepted and honoured, 0 drift).
- The `sch_gd_levers` pin (interior_pin_labels) and `single_sheet_global_labels`.
- The constraints sidecar for PCB placement, `render_pcb(per_layer=True)`, and
  `autoroute(engine="best")` (clean in 81 s, with a census of every engine).

## Tools that hurt or were missing
- `build_project`'s result does not report `draw` declines. I had to infer them from
  `layer2.engaged` (user_pose entries).
- The subsystem block packer runs before poses, so frames overlap afterwards. There is no knob to
  order or fix blocks, and no `place` for a recognizer-anchored op-amp unit (gated; override
  shorts nets). Sheet arrangement ended up being random search over spec perturbations.
- `subsystem` leaks into the symbol fields but not the footprint, giving 42 parity warnings.
  `decouples` can't target a multi-unit part.
- `place_board` (cascade and global) produced poor floorplans for this 42-part board. Region
  keep-ins produced overlapping courtyards. I had to hand-place everything via constraints.
- rc_lowpass/decoupler templates render signal nets as PWR_FLAG-style glyphs with net names (the
  small diamonds on AINx_F): ugly, and it warns "no recognised rail glyph".
- The lever-budget search is very slow on this box (37 min) for a small gain.
- The live MCP server was stale (known issue SR-1795), so I called everything via Python.

## Honest assessment
The PCB is good: tidy left-to-right flow, fully routed, DRC-clean, GND plane. But the placement
is effectively mine, done through the constraints sidecar, not the placer's.

The schematic is decent: four identical, textbook-looking channel blocks, labelled ADC and POWER
blocks, ERC-clean, parity-clean net names. Its weaknesses:
- large whitespace from the block packer;
- a crowded J2 corner (the remaining 1 lethal + 6 hard);
- glyph clutter at the U1E/C9/C12 power stack;
- the PWR_FLAG-style diamonds on signal nets.

Getting a sheet without overlapping frames took trial and error, not a controllable tool.

## Files
- Final: afe4ch.kicad_pro / afe4ch.kicad_sch / afe4ch.kicad_pcb, erc.json, drc.json,
  afe4ch.constraints.json (PCB placement), afe4ch.spec.json (base spec copy, U1 per-unit),
  afe4ch.spec.final.json (the full spec with subsystems and draw that built the final schematic).
  The final schematic was built from afe4ch.spec.final.json with
  `single_sheet_global_labels=True, sch_gd_levers={"interior_pin_labels": true}` (plus
  `strict_wire_on_pin=False`, `strict_net_merge=False`; the result reports none of either).
  The PCB was built from s4d.json + constraints and routed via route_serial (r4/).
- renders/: final schematic and PCB (composite + per layer) plus the iteration renders I looked at.
  Build dirs b0–b38 / p* / r4 hold every intermediate result.
