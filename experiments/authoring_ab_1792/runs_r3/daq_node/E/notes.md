# Arm E — daq_node: agent decides layout, kicad_mcp does mechanics

Checkout: `~/SilkRoute` @ 4280e759 (tools called from Python; live MCP server not used).

## Final deliverables (this directory)

| file | what |
|---|---|
| `daq_node.kicad_pro/.kicad_sch/.kicad_pcb` | final project, flat single A3 sheet (multi-unit U6 forbids a hierarchy, SR-229 v1), routed 4-layer 100x80 mm board |
| `daq_node.spec.json` | the spec as built: original parts/nets, U6 expanded to the per-unit form (5 entries), `board.size_mm=[100,80]`, and a 95-entry `draw` list (`daq_node.spec.orig.json` = untouched original) |
| `daq_node.constraints.json` | 89 `fixed` entries (every footprint; x, y, rotation, `lock: true`) |
| `gen_spec.py`, `gen_cons.py` | the generators I wrote for the `draw` list and the board constraints (my layout is these two files) |
| `erc.json`, `drc.json` | `kicad-cli sch erc --severity-all`; `kicad-cli pcb drc --schematic-parity --refill-zones --severity-all` |
| `daq_node.route.json` | autoroute result, from `route_serial.py … best` |
| `renders/FINAL_schematic.png`, `renders/FINAL_pcb.png` (+ `final_pcb_*_Cu.png`) | final renders |
| `renders/` (other files) | every render I looked at while iterating (it1…it5 zooms, final1/final2/final3, baseline_nodraw_sch.png) |
| `final1_backup/` | the alternative schematic without `single_sheet_global_labels` (cleaner looking, but 212 parity items). See the trade-off section. |

Final build call: `build_project(spec, ".", place_board=True, generate_pours=True, pour_power_planes=True, pour_thermal=False, single_sheet_global_labels=True, sch_gd_levers={"label_outward_justify": True}, preserve_edits=False)`.

## Final numbers

- **ERC**: 0 errors, 1 warning (`unconnected_wire_endpoint`, a 0.0127 mm wire stub the emitter produced).
- **build_project lethal report**: wire_on_pin 0, net_merge 0, visual_short 3 (power-glyph overlaps), wire_on_body 6 (op-amp output and feedback wires running along the MCP6004 triangle edge).
- **DRC (`--refill-zones`)**: 4 errors (`drill_out_of_range`: four 0.2 mm vias on USB_CONN_DP/DM that the router added, below the fab's 0.3 mm minimum); warnings: 56 `via_dangling`, 34 `silk_overlap`.
- **Unconnected: 82**, of which 68 are GND. See the GND-plane finding below: with the zones filled by pcbnew's `ZONE_FILLER` instead, the same routed board has **16** unconnected and no dangling vias.
- **Schematic parity: 19** (13 `footprint_symbol_field_mismatch`, the missing "Subsystem" field; 6 `net_conflict`, all on no-connect pins: J1 SBU1/SBU2, J3.5/6, J4.7/8). 0 real net mismatches.
- **Placement fidelity on the board**: 89/89 footprints exactly at my x/y/rotation (checked with `checkpos.py`).
- **Routing**: `best` picked Freerouting (142 vias, 2074 mm of track). KRT timed out after 1200 s. Wall time 3454 s.

## How I expressed the layout

**Schematic** (`gen_spec.py` → `draw`, 95 entries, 92 of 93 placement instances posed; U1 is the root):
- U1 is the only part left to the solver. Every other multi-pin part is a `place` in one rigid tree hung off U1:
  - J3 is to the right, aligned `U1.2=J3.1`, so GPIO0..15 are straight horizontal wires. J4 sits right of J3 and is connected by labels.
  - U2 is to the left, mirrored, aligned `U1.56=U2.1` (the QSPI rows line up).
  - Y1 is to the left, aligned to XOUT; J2 is below Y1; SW1 is behind U2.
  - Two decap rows (7 + 6) sit above U1.
  - The buck U5 is placed off the decap row. U3, D3, R10 and J5 are placed off U5.
  - The USB-C J1 is placed off U2; U4 is below J1, with R4/R5 to its right.
  - Analog: U6 units 1-4 are stacked right of J4 (pitch 40.64). D4-D7 sit above each unit with COM over the + pin. Each feedback R sits under its unit (rot 270). U7 is placed off unit 2; U6E, C40, C41 and J6 are placed off U7.
- 2-pin parts go on chains:
  - crystal: `U1.21 → R1 → C2 → to Y1.3` and `Y1.1 → C1 → to U1.20`
  - RUN: R8 pull-up, then SW2
  - QSPI_SS pull-up R7
  - BOOTSEL: SW1 → R6
  - status LED: R9 → D1
  - power LED: R10 → D2
  - VIN: J5 → C20 → C21 → branch to VIN and EN
  - buck: BOOT (C22), SW node (branch `to C22.2` and L1 → C24 → C25), FB divider (R21, R20), VCC (C23)
  - LDO caps C3/C4
  - CC1/CC2: R2/R3
  - each AFE channel: a + chain (`to D.3` + Cin + Rin + label), a − chain (Rg + `to Rfb.2`) and an output chain (Rout + Cadc + label + `to Rfb.1`)
  - I2C/ALERT pull-ups R50-R52
- 15 one-step `label` chains force net-name rendering for J4, I2C, ALERT and PG nets at U1.
- Lever pinned: `label_outward_justify` (without it, labels on left-facing pins were drawn across the pins). Build flag `single_sheet_global_labels` gives parity.

**Board** (`gen_cons.py`, planned with my own courtyard/ratsnest plotter `boardplan.py`, 0 courtyard overlaps):
- USB-C on the top edge at rot 180 so its edge line sits on the board edge. ESD and 27 Ω resistors run straight down to the RP2040's USB pins.
- Buck + LDO in the top-left. J5 is in the corner.
- RP2040 in the centre with a ring of 13 decaps. Flash is top-left (QSPI side), crystal is below (XIN/XOUT side).
- J3 (GPIO_A) runs vertically along the left edge. J4 (GPIO_B) runs along the bottom edge at rot 270, so pin 1 sits nearest the MCU's GPIO16 corner.
- AFE on the right: SOIC-14 in the middle, channels 1-2 on its left and 3-4 on its right (following the MCP6004 pinout). J6 is on the right edge and the ADS1115 below with its pull-ups.
- GND plane on In1, +3V3 plane on In2, solid pad connection.

## Where the tools did NOT do what my layout said

1. **Decaps moved after posing.** Every posed decap was re-homed by a downstream mover despite the "posed parts are frozen" contract. Diag records `decoupler … retracted`, and `run.positions` drifts from the posed positions:
   - C11/C12/C13 moved 6-13 mm; C4 moved 16.5 mm (to U5's PG corner).
   - C40 moved 86 mm and C41 29 mm.
   - In it1 (7.62 mm pitch), C7-C17 drifted 14-56 mm into a staircase. That was likely a declash reaction to text crowding; at 12.7 mm pitch that went away.
2. **Recognizers keep drawing over explicit poses even with `override: true`.**
   - `qspi_flash` still renders the six QSPI nets as labels on both sides, even though I lined U2 up so they could be six straight wires. I could not say "draw these as wires": a `to` from several entries into the same part retracts the earlier entry (SR-1205 gate). That is also what happened to my first crystal drawing (XOUT retracted, `user_pose dropped nets ['XOUT']`).
   - `opamp_noninverting` partially retained R32/R36/R40/R44. In it5 channel 2's output chain declined (`foreign wire … runs through posed body C33`), because the router drew ADC2 as a wire into U7, which I had aligned on the same row.
3. **Phantom common pins.** My first output/feedback chains declined on `crosses foreign pin tip U6#u1.11`. MCP6004's V-/V+ (unit 5) are modelled at ±7.62 on every gate unit, though they are not drawn there. I moved the feedback return from row +7.62 to +10.16 to get past it.
4. **The grammar cannot say "wire the local cluster, label the far member".** A chain claims a net only if it wires every member, so any net with one far member (RUN→J4.14, QSPI_SS, SDA/SCL/ALERT, +5V, +3V3) loses the chain's wires. Those parts are placed where I said, but the router re-connects them, often with duplicated labels ("RUN RUN" next to R8/SW2).
5. **`single_sheet_global_labels` promotes wire-drawn nets to on-wire global labels.** Parity drops 212 → 19, but some new labels land on part bodies (XTAL_R on R1, LED_STAT on R9, BUCK_VCC on U5, CC2 on R3). `wire_net_names` did the same with more clutter (renders/final2_*). I shipped the parity-clean version. The cleaner-looking, parity-dirty version is in `final1_backup/` (ERC 0/0 errors, parity 212: 99 `/`-prefixed and 94 `Net-(…)` names).
6. **Board, GND plane.** `kicad-cli pcb drc --refill-zones` leaves the In1 GND zone with NO fill on the routed board, while it fills fine on the unrouted board. Freerouting put 71 signal segments on In1, the "GND plane" layer.
   - Result: 68 GND unconnected + 56 dangling GND vias.
   - Filling the same file with pcbnew's `ZONE_FILLER` and running DRC without refill gives 16 unconnected, all genuine (`ztest3/`).
   - Also, the router has no way through `route_serial.py … best` to keep In1/In2 as planes.
7. **Routing residual (the 16).** These are my placement's fault, mostly QFN escape congestion:
   - the decap ring sits 5.5 mm from the RP2040 centre on all four sides;
   - J4's GPIO24-29 have to come from the MCU's right side around to the bottom edge;
   - ALERT (U1↔U7↔R52), XIN, USB_DM, PWR_GOOD, GPIO3, GPIO10, GPIO16, one +3V3 and one GND stub.
   - Also 4 undersized 0.2 mm vias from the router.
8. **Paper size.** The sheet flips A3↔A2 on a ~10 mm change in extent (it3 went to A2). I tuned gaps to keep A3.
9. No `place` or chain entry was declined in the final spec. The only placement-level drift is item 1.

## Cost / time

- Started 08:51. Worked until ~10:25, then the run was **interrupted by an API rate limit ~10:25 → 12:12** (no work during that gap). Resumed 12:12 and finished ~12:40.
- Active agent time ≈ 2 h: about 35 min reading the grammar, symbols and footprints before the first build.
- Builds on a heavily loaded box (load 33-42 on 24 cores):
  - 5 schematic iterations of 6-10 min each (diag runs with `_run_once` + `emit_bundle`, and 3 `build_project` finals);
  - 1 board-only build (1.5 s);
  - 1 route, 58 min including waiting for the FR lock.
- For comparison, the tool-only baseline (same per-unit spec, no `draw`, `baseline/`) took **99 min** to emit and produced an A1 sheet with sheet-long wires (renders/baseline_nodraw_sch.png). It was ERC-clean but had visual_short 10 and wire_on_body 18, against 3 and 6 for my final. Posing everything made the emit ~10x faster.
- I routed only once. That route came from `bt1/` (board-only build), whose `.kicad_pcb` is **byte-identical** to the final `build_project` board (`cmp`). So the routed file is the wrapper's output for exactly the final board; it was copied in rather than re-routed (another ~1 h under the lock).

## Honest assessment

- **Schematic: works, and it is the clear win.** An agent can drive `place` + chains to get a coherent, block-structured single A3 sheet, and the tool keeps it ERC-clean and netlist-exact:
  - power top-left, USB and flash left, MCU centre with straight-wired GPIO_A, labelled GPIO_B, the 4-channel AFE as four identical stacked op-amp drawings, and the ADC to the right;
  - it is far more readable than the tool's own 99-minute A1 layout, and faster to produce;
  - the `preview.py` rigid-offset check made `place` predictable to the millimetre.
- **But the agent does not fully own the result.**
  - Downstream movers ignore poses for decaps (item 1).
  - Recognizers still own some nets' rendering (QSPI labels, item 2).
  - The claim-all-members rule means "local wires + one far label" can't be said, so ~a third of my chain wiring is re-done by the router.
  - Text/label placement is entirely the tool's, and it is where most of the remaining ugliness is: overlapping value/ref text, labels on bodies after global-label promotion, duplicated RUN labels.
  - The parity-vs-legibility knob forced a visible trade.
- **Board: placement fidelity was perfect (89/89 locked exactly), but the routed result is poor.**
  - 82 unconnected in the official `--refill-zones` DRC. Most of that is a zone-fill/plane-layer mechanics problem, not placement (16 with a pcbnew fill), plus 4 fab-violating vias.
  - I would loosen the decap ring and move J4 to the right-hand/bottom-right to cut the escape congestion, but a second route did not fit the budget after the interruption.
- Net: "agent decides layout, tools do mechanics" is viable and already beats the tool alone on legibility and emit time. Its ceiling is set by the mechanics layer not honouring poses everywhere and by label/text placement. On the board, it is set by routing/plane handling I could not steer through `autoroute best`.
