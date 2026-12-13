# daq_node — arm E (agent layout, MCP mechanics), claude-sonnet-5-5

## Final numbers (daq_node.kicad_pcb = Freerouting pass 1, routed_pass1.kicad_pcb)
- ERC (erc.json): 0 violations.
- DRC (drc.json, --schematic-parity --refill-zones): 0 errors; 37 warnings = 36 silk_overlap (ref-designator text on a dense
  hand-placed board) + 1 via_dangling. **3 unconnected items** (+1V1 U1.23 stub, QSPI_SD3 U1.51<->U2.7, USB_CONN_DP J1.A6 stub).
  Schematic parity: 0.
- Netlist partition (build_project): ok, no merged/split nets. lethal_wire_on_pin: 0 (final).
  Remaining sch flags: 3 lethal_visual_short (2 power-glyph-on-body, 1 inter-net crossing), 2 wire_on_body at U6 (all report-only).
- Route: freerouting, 661 s wall (queue-free), 3 unconnected after. A second pass (routed_pass1 -> routed2) was queued behind
  other arms' Freerouting users for >30 min and not awaited; it is NOT part of the result.

## How the layout was expressed
- Schematic: ONE flat sheet (multi-unit U6 refuses hierarchical builds: "SR-229 v1" NotImplementedError). `draw.py` = 81 entries:
  U1 root; `place` for U2 (mirror y, pin-aligned so 6 QSPI wires are straight), J3 (aligned U1.2=J3.1), J4, J1/U4/R2/R3, J2, Y1 block,
  14 decaps as two rows above U1, U5/J5/U3, the four U6 units stacked, U7, J6, pull-ups; `chain`s for USB series R4/R5, LED R9->D1,
  buck input caps (+ `to` J5.1), VCC cap, BOOT cap, SW->L1->C24/C25->D3, LDO caps, per-channel Cin/Rin and Rout/Cout legs, with `label` ends.
- Board: `layout.py` writes daq_node.constraints.json with a locked fixed entry for all 89 footprints (hand-chosen x,y,rot on a
  100x85 mm board; headers on left/right edges, USB-C top, buck top-right, LDO bottom-right, analog bottom-left); build_project(place_board=True,
  generate_pours=True, pour_thermal=False). Placement DRC-clean first time after fixing 4 courtyard overlaps.
- Board and schematic layouts are independent in the tool (no link), so schematic grouping and board grouping were decided separately.

## Where the tools did NOT do what the layout said
- 30/81 entries first DECLINED because a Layer-2 recognizer (qspi_flash, usb_front_end, rc_lowpass, opamp_noninverting, crystal) already
  posed those parts; fixed by `"override": true` on every entry (then 81/81 posed, 0 drift).
- First build REFUSED (strict_wire_on_pin: BAT54S D4/D6 pin-stub rake) and wrote nothing; the final layout (shorter gaps, D above Rin) cleared it.
- A leader-moved warning: R8 could not follow R7 (recognizer re-posed R7) before override.
- Not expressible: crystal-load/feedback loops with `to` around op-amp bodies (used labels instead); top/bottom IC pins cannot anchor chains
  (decaps above U1 are glyph-connected, not wired); no absolute coordinates on the sheet (everything relative; one free root);
  U6 power unit (U6E) and D4-D7 ended up cluttered; J3/J4 pin labels crowd; J1 labels overlap neighbours.
- Hierarchy impossible (multi-unit gate), so a ~A0-size single sheet; the whole sheet reads small.

## Time / cost
~3 h agent time. Wasted: an 18-min single-sheet baseline build I killed; ~35 min Freerouting queue wait + 11 min route; each full schematic
build 2.5-7.5 min (box load), board-only builds 1 s (very good for iterating the PCB).

## Honest assessment
Mechanics worked well: ERC 0, netlist-exact, parity 0, locked board placement honoured exactly, pours + routing 99%+. The agent-decides-layout
grammar is expressive for fan-outs, series legs and aligned connectors but costly: relative-only placement forces blind guesses about gaps,
recognizer overrides are mandatory, and one cannot iterate cheaply. Schematic is legible but not polished (cluttered op-amp blocks, label
overlap); PCB is routed but not tuned (3 opens, long J3/J4 fan-out traces, no manual decap tuning). A second routing/placement iteration would
likely close the 3 opens.
