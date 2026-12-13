# daq_node — arm E (agent layout, MCP mechanics), claude-opus-5-5

## Final numbers
| check | result |
|---|---|
| ERC (`kicad-cli sch erc --severity-all`) | **0 violations** (`erc.json`) |
| DRC (`kicad-cli pcb drc --schematic-parity --refill-zones --severity-all`) | **0 errors**, 92 warnings, all `silk_overlap` (`drc.json`) |
| Unconnected items | **0** |
| Schematic parity | **0** items |
| `build_project` `netlist_partition` | ok: 81/81 nets, merged 0, split 0, renamed 0 |
| Sheet lethals reported by build | wire_on_pin 0, wire_on_body 0, other 0, **visual_short 2** (overlapping rail glyphs on adjacent J3/J4 power pins, see below) |
| Router | `best`: Freerouting won (0 unconnected / 0 DRC / 125 vias / 2344 mm). KRT left 11 unconnected (`route_result.json`) |
| Board | 90 x 70 mm, 4 layers, GND pour + power plane (`generate_pours`, `pour_power_planes`, `pour_thermal=False`) |

## How I expressed the layout
* **Schematic**: `gen_spec.py` writes the spec copy `daq_node.spec.json` (U6 expanded into 5 per-unit entries, plus `board.size_mm`/`origin_mm` and `draw`). There are 117 `draw` entries and every one of the 93 part bodies is named in at least one (`place` or chain). U1 is the root and everything else is placed relative to it.
  * MCU: J3 to the right of U1 with pin alignment `U1.2=J3.1`, and J4 to the right of J3. GPIO nets are forced to net labels on both ends with `{label:true}` chains. U2 is to the left (mirrored), aligned `U1.56=U2.1`, and the 5 QSPI nets are drawn straight with `to` chains. QSPI_SS gets a chain with R7/R6 as `shunt_up` and ends `to U2.1`. Crystal: Y1 rotated 270 and aligned to XOUT, with an XOUT chain (R1 series, C2 shunt, `to` Y1.3) and an XIN branch chain (`to` Y1.1, C1 shunt). LED chains come off GPIO25 and D2. SW1/SW2/R8 sit below U1, and the 13-cap decoupling bank is a row above U1.
  * Power: U5 sits above U1, with J5 mirrored and aligned to VIN. The VIN chain has C21/C20 shunts, `to J5.1`, and a branch `to` EN. There are chains for VCC (C23), BOOT (C22 shunt_up), SW (L1 series plus `to C22.2`) and FB (R20 up, R21 down). PWR_GOOD is a forced label. U3 sits to the right with C24/C25/C3/C4 around it.
  * USB: J1 is far left, aligned to VIN, with CC pulldown series chains, U4 aligned to D+, a VBUS branch to U4.5 plus D3, and R4/R5 series chains ending on labels.
  * AFE: U6 units 1–4 are stacked in a column, each with a BAT54S rotated 90 so COM faces the + input. Each channel has 3 chains: input clamp/RC, output (Rf shunt, Rout series, Cout shunt, label), and FB (Rg shunt plus `to` Rf.2). J6 is mirrored with forced labels. U7 sits to the right with forced I2C labels, and the pullups R50/R51/R52/R22 form a row above U7.
* **Board**: `gen_pcb.py` writes `daq_node.constraints.json` with `fixed`+`lock:true` for all 89 footprints, hand-placed:
  * GPIO_A on the left edge and GPIO_B on the bottom edge, matching the RP2040 pin sides.
  * USB-C on the top edge with its mouth up. VIN header on the top edge, analog-in on the right edge, SWD on the bottom edge.
  * Flash top-left of U1, beside the QSPI pins. Crystal bottom-left, beside XIN/XOUT. A decap ring around U1.
  * Buck and LDO in the top-right quadrant.
  * AFE on the right: two channel rows above and two below a 270°-rotated MCP6004, then the ADS1115.

  I checked overlaps with a courtyard self-check plus `schematic=False` builds (0.8 s each). Final placement: `legal: true`, 0 collisions, `outline_ok`.

## Where the tools did NOT do what I said
1. **`place` on recognizer-owned parts was declined silently-ish** in v1. `opamp_noninverting` owned U6#u1–4 and `qspi_flash` owned SW1, so those placements were dropped and the units landed scattered. I needed `override:true` on every `place`, not just on chains.
2. **Chains on nets with hidden stacked pins never claim.** VBUS has J1.A9/B4/B9 stacked on A4, so my VBUS chain "did not reach every pin" and the run was undrawn (router-owned). USB_CONN_DP/DM chains were left to the router for the same reason. I could not express "wire J1 D± to U4" because of the pin-order crossing.
3. **The single-sheet global-label promotion (`single_sheet_global_labels="one"`) adds vertical global labels I did not ask for** on almost every drawn net (VIN_12V, BUCK_VCC, SW, BOOT, BUCK_FB, XOUT, XTAL_R, LED_STAT, AIN*_F, AMP*, FB*, CC1, CC2…). They sit at pin tips, sometimes over parts. When J3 was wired (v3), they stacked vertically on the GPIO wires, which is why I switched J3 to labels. Turning promotion off (v4b) gives **72 renamed nets** (parity broken), so I kept the default and accepted the clutter.
4. **Rail glyphs on adjacent connector pins overlap** (J3 17–20, J4 15–18): 2 `lethal_visual_short` entries. The grammar has no way to fan out rail pins: a run on a rail is never drawn, and `label` on a rail just ends on the glyph.
5. **Gaps that "follow" the leader can still collide.** In v1/v2, C24/C25 and R22 "could not follow" their leaders and one landed on U5's body. I re-anchored them to stable parts.
6. Two entries were ORDER-BOUND and re-ran (QSPI_SS, U6#u2 output). They were posed fine, with 0 drift.
7. A pose cannot move the *label text* of a forced label, and I could not set label sides. Some text near U4/R4 still overlaps.
8. My own mistakes, not the tool's:
   * Conn_01xN pins face left natively, so I wrongly mirrored J3/J4 in v1/v2.
   * I routed a copy named `daq_node.unrouted.kicad_pcb` without a matching `.kicad_pro`, so the router ran with no design rules: 41 unconnected, 40 track_width errors (`iter/route_norules/`). Re-routing the real `daq_node.kicad_pcb`, beside its `.pro`, came out clean.

## Iterations / time
* 7 full schematic builds (~5–7 min each, 280–430 s wall) and ~6 board-only builds. 3 routes of ~16–26 min each; one route was clean on the identical placement before the final one.
* Agent wall time ≈ 2 h 06 min (17:52 → 19:58), of which roughly 60 min was waiting on builds and routes.
* Renders I looked at: `renders/schematic_iter_v1..v5.png`, `renders/schematic_final.png` (+ 300 dpi + crops), `renders/pcb_placed_unrouted.png`, `renders/pcb_routed*.png`.

## Honest assessment
* **Board side: worked well.** Hand-locking 89 footprints from a coordinate table was cheap: fast board-only builds, a courtyard self-check, and the placer's legality verdict. The tool layer did everything else cleanly: pours, rules, Freerouting, DRC. The result routes 100 % with 0 DRC errors and 0 parity items on a roomy 90x70 board. A tighter board would have needed more iteration.
* **Schematic side: partially worked.**
  * The draw grammar let me fix the macro structure, and that is where the improvement over the auto-placer is real: power across the top, decap bank, MCU with flash/crystal/headers, and four identical, readable op-amp channels.
  * Some local structures came out nicely: the VIN/BOOT/SW/FB pins of the buck, the AFE channels, the QSPI bus.
  * But I do not fully control the sheet. The promoted global labels, the router's label choices on nets I could not claim (USB D±, VBUS, rails), and the label text placement leave visible clutter. The worst spots are around U4 and on the J3/J4 power pins (2 visual shorts).
  * The sheet is also sparse: lots of empty area at the top-right and between the MCU and the AFE.
* **Cost**:
  * About 117 hand-written draw entries, ~2 h of agent time and 7 slow builds.
  * Each schematic iteration costs ~6 min, so polishing details by eye is expensive.
  * Declines are loud and well explained, which is what made it workable at all.
