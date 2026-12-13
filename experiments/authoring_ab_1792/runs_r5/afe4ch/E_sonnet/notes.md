# afe4ch arm E (sonnet) - agent layout, MCP mechanics

Final numbers (kicad-cli, `pcb drc --schematic-parity --refill-zones`; `sch erc`):
- ERC: 0 violations (all severities). DRC violations: 16, all `silk_overlap` (cosmetic ref/value text). Unconnected: 0. Schematic parity: 0.
- Routing: Freerouting via route_serial.py "best": complete, 2-layer, GND pour.

Files: afe4ch.kicad_pro/.kicad_sch/.kicad_pcb (routed), afe4ch.spec.json, afe4ch.constraints.json (all 42 refs fixed+locked, board 96x64 mm),
erc.json, drc.json, sch_render.png, pcb_routed*.png, pcb_unrouted.png, afe4ch_built_unrouted.kicad_pcb.

## How the layout was expressed
- Board: explicit x/y/rot for every footprint in constraints.json, build_project(place_board=True, generate_pours=True). Honoured exactly (locked_anchors). Plan: quad op-amp central, channels 1/2 left, 3/4 right, ADC+host+LDO on the right/bottom. Positions were a rough first pass; one iteration only (routing queue was slow).
- Schematic: `draw` entries: `place` for J1 (sheet-left, rot 180), U2/J2/U3/C9/C10/R17/D1, chains on U1 pins (input: gap, shunt_down C, series R, label; output: series R, shunt_down C, label), BAT54S `place` above input cap, pull-up chains on U2, decoupler chains on U3.

## Where the tools did NOT do what the layout said
- The MCP6004 multi-unit part is the problem. Any `place` of a U1 unit body (U1#uN) is declined while the opamp_noninverting recognizer owns it; with `override: true` the unit places shipped but chain-posed parts (anchored on the unit) stayed at the pre-place frame -> parts 100-300 mm from their unit, diagonal wires across the sheet, and in two variants an open net (FB1.., AIN1_F split) or a refused build (short AIN2_F/AMP2). Referencing U1 units as `relative_to` for J1 also opened FB nets. Hierarchical sheets with multi-unit parts are refused (SR-229 v1). So the op-amp unit positions (and R2/R3 feedback poses) are the recognizer/generic placer's, not mine; my unit `place` entries and the R3/R2 entries were DECLINED and are still in the spec (documented declines).
- Net effect: the shipped schematic has each channel legible and ERC/netlist clean (per-channel loops, labels), but the channels are scattered across a large sheet (J1 bottom-left far from the stages) rather than in the column I specified. The in+ input RC chain has crowded labels/values (AINx_RAW/AINx_F text overlaps). Several chains initially declined with "foreign wire through posed body C1" depending on unrelated placements (order-bound, retried).
- `draw.drift` reports 20-150 mm drift for many posed parts in some variants; the shipped variant has chains posed and no netlist partition warnings.

## Time / cost
~1h45 wall (11:30-13:15), of which ~25 min waiting in the serialized Freerouting queue; builds 45-330 s each; ~12 builds, mostly diagnosing the multi-unit placement failure.

## Honest assessment
Mechanics (files, nets, ERC, parity, pours, routing) were excellent and the board half of "agent decides layout" worked exactly (locked positions honoured, 100% routed, 0 parity). The schematic half only partially: for a design dominated by a multi-unit op-amp the agent cannot actually pose the units, so the sheet layout is largely the tool's. The board layout is a rough first pass (long J1->right-channel and ADC traces, 16 silk overlaps); a second iteration on part positions would improve it.
