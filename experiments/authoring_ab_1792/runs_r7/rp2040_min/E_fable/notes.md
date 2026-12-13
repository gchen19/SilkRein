# rp2040_min — arm E ("agent layout, MCP mechanics"), Fable

Model `claude-fable-5-1`; code under test `~/SilkRoute` (main @ 16aeaf4c).
Everything here was produced through `rp2040_min.spec.json` (`draw` + `board`), `rp2040_min.constraints.json`
and tool arguments only — no KiCad file was hand-edited. `make_spec.py` / `make_constraints.py` regenerate
both inputs; `build.py` is the exact `build_project` call; `build*.log` / `build_result.json` are the tool's own
reports per iteration.

## Final numbers (routed project, independent `kicad-cli` runs — `erc.json`, `drc.json`)

| check | result |
|---|---|
| `kicad-cli sch erc --severity-all` | **0 errors, 0 warnings** |
| `kicad-cli pcb drc --schematic-parity --refill-zones --severity-all` | **0 errors**, 10 warnings (all `silk_overlap`: reference/value silk text on neighbouring parts) |
| unconnected items | **0** |
| schematic parity | **0** |
| `build_project` | `ok`, `netlist_partition` exact (55 nets, 198 pins, 0 merged/split/renamed), lethals 0/0/0, `placement.legal: true`, 63/63 `draw` entries posed, drift 0 |
| route (`route_serial … best`) | `engine_chosen: freerouting`, DRC clean, 0 unconnected, **64 vias, 1613 mm track** (558 segments: 422 F.Cu / 136 B.Cu), 143 s route; census: `krt` timed out at its 430 s budget with 14 unconnected + 1 `copper_edge_clearance` (fab veto), `krt_then_fr` skipped because its KRT stage timed out; wrapper waited 0 s for a foreign Freerouting |
| board | 64 × 54 mm, 2 layers, 40 locked footprints, GND pour (`generate_pours=True, pour_thermal=False`) |

Files: `rp2040_min.kicad_pro` / `.kicad_sch` / `.kicad_pcb` (routed), `rp2040_min_unrouted.kicad_pcb`,
`rp2040_min.kicad_pcb.route.json`, `erc.json`, `drc.json`, `renders/sch_final.png`, `renders/pcb_final*.png`
(composite + F.Cu + B.Cu), plus the per-iteration renders I looked at (`sch_v1..v4`, `pcb_v2..v4`, crops).

## How the layout was expressed

### Schematic (single sheet, 63 `draw` entries, every one `override: true`)

Frame: U1 (RP2040) is the origin; every other multi-pin part is a `place` relative to it, every 2-pin part is
posed by a chain hanging off a pin, so no part's position comes from the placer.

* **Flash** `U2` left of U1, `mirror: y`, `align pin:U1.56=U2.1` — the W25Q16 pin order (CS, CLK, IO0, IO1,
  IO2, IO3) is the RP2040's QSPI pin order at the same 2.54 pitch, so five `to` chains draw the bus as
  straight wires; the SS line carries the 10k pull-up (`shunt_up R7`) and a `branch` with `R6` + `SW1`
  (BOOTSEL) standing above it and the `to U2.1` run continuing.
* **RUN**: chain off U1.26 — `R8` pull-up up, `SW2` down, then `label` (J4.14 gets the per-pin label).
* **Crystal** `Y1` left of U1 on the XIN row (`mirror: y`, `align pin:U1.20=Y1.1`); XIN is a chain
  `gap, shunt_down C1, to Y1.1`; XTAL_R is a chain off `Y1.3`: `C2` down, `R1` in series, `label` (XOUT).
  The XOUT side is a label because the XOUT pin is 10.16 mm below XIN and every wired return path ran
  under the three GND glyphs.
* **GPIO0-15**: `J3` right of U1, `align pin:U1.2=J3.1`, 16 `to` chains → straight wires.
* **GPIO16-29**: `J4` below J3; labels at the MCU (`gap 2.54, label`). v1 drew these as a 13-leg
  staircase (`gap g_i, to J4.n corner vh`, outer leg for the upper net) and it *did* draw — but the
  `one_global_label` parity pass then stood a global-label flag across each leg, which was less legible
  than names.
* **SWD / GPIO25 / USB at the MCU**: `gap 2.54, label` chains force label rendering so the router never
  tries a sheet-crossing wire.
* **USB**: `J1` bottom-left (below the SWD header `J2`, which is below U2); `U4` 43 mm right of J1 so the
  facing label texts do not touch; `R4`/`R5` in series off U4.6/U4.4 ending on labels (USB_DP/USB_DM);
  CC pull-downs `R2`/`R3` as `shunt_down` off J1.A5/B5 at staggered gaps past the D±/CC label texts.
* **Power**: `U3` above U1 (`align pin:U1.48=U3.3`); input chain `gap, shunt_down C3`; output chain is the
  3V3 decoupling bank — eleven `shunt_down` caps at 7.62 pitch ending on the rail glyph. The three 1V1
  caps are `place`d at the right end of that row.
* **LEDs**: `R9`/`R10` placed horizontally (`rotation 90`) right of J4, `series D1`/`D2` chains off pin 2.

### Board (`rp2040_min.constraints.json`, 40 `fixed` entries, `lock: true`, 64 × 54 mm)

U1 at (26, 27) rot 270: after that rotation the QFN's GPIO0-11 edge faces the top header (J3 along the
top edge, pin 1 at the right so GPIO0 sits over the MCU's GPIO0 corner), GPIO18-29 face the bottom header
(J4 along the bottom edge, pin 1 left), GPIO12-17 / XTAL / SWD / RUN face left (crystal cluster, SWD header
on the left edge, RUN button bottom-left), and QSPI / USB / VREG face right (flash top-right with the SS
pull-up and BOOTSEL button, USB series resistors → ESD array → USB-C on the right edge with the opening
flush, LDO + 10 µF pair under the receptacle). Decoupling caps sit on the first free ring outside the pad
ring with pad 1 toward the power pin and a 1 mm USB channel kept free between C9 and C10; GPIO exits have
≥ 0.5 mm courtyard clearance from the caps on each edge.

## Where the tools did not do what the layout said

Things I asked for that the engine refused, changed, or that could not be said:

1. **A shunt does not advance the node's net.** `[shunt_up R6, series SW1]` on the SS line declined ("SW1
   has no pin on net QSPI_SS"): after a shunt the node is still on the run's net, so a part on the shunt's
   far net cannot follow in series. There is no vertical `series`, so "resistor up, then button" has to be
   `shunt_up R6` + a separate `place SW1 above R6` and the router closes the 1.27 mm BOOTSEL wire (it did,
   and also hung a BOOTSEL label on it).
2. **One decline empties the whole entry and the recognizer's pose stays.** When the SS chain declined, the
   `qspi_flash` recognizer's R6/R7/SW1 shipped in its place and my RUN chain then collided with *that* R7 —
   two declines that read as two problems but were one.
3. **A `place` cannot follow its leader through a wire.** SW1 above R6 (v3) was left where the placer had
   put it because the RUN run crossed the column; the fix was mine to make (move R6, shorten RUN).
4. **A run on a net the chain does not fully reach is dropped** (SR-2018): the U4.6→R4 and U4.4→R5 stubs on
   USB_CONN_DP/DM and the U3.3→C3 stub on VBUS were not drawn; the router then put per-pin labels there
   (and `wire_net_names` added a second text on the same stub at U4 — the one visible overlap left).
   Ending those on `label` was not an option either: on a rail the terminator becomes the rail glyph laid
   horizontally under the run, which the lethal classifier calls `wire_over_power_glyph` (v1).
5. **The parity pass redraws wired nets.** `one_global_label` adds a global-label flag to every net drawn as
   bare wire; in v1 it stood the flags vertically across the GPIO0-15 bus and the GPIO16-29 staircase legs.
   Pinning `wire_net_names` gave it a horizontal label to promote and the flags now lie on the wires, but
   that is a tool choice I could only steer, not place; and it is why the staircase (which drew exactly as
   written) was replaced by labels.
6. **Nothing can be said about a vertical pin.** The RP2040's six top power pins and their rails/decoupling
   cannot anchor a chain, so the `+3V3`/`+1V1` glyphs on them and the overlapping `+3V3+3V3` texts on
   pins 48/43 are the power pass's, and the 1V1 caps had to be `place`d (glyph-per-pin) rather than drawn
   as a bank off a pin.
7. **Crystal GND24 is a 4-pin part** — no `series`/`shunt`; it is a `place` and the chains run `to` it.
8. **Board side**: every footprint went exactly where the constraints said (0 drift, `legal: true`), but the
   placer's legality is 0.25 mm stricter than KiCad's courtyard rule, so a hand layout needs ≥ 0.5 mm
   between courtyards — 15 nudges after v2. Silkscreen reference placement is the tool's (10 overlaps).
9. **Router**: Freerouting's result is DRC-clean but not what a hand would draw — the QSPI bundle detours
   over the top of U2, the USB pair takes vias, 64 vias overall. `best` reported KRT's partial honestly.

## Iteration log

* **v1** (455 s build): 7 of 62 entries declined — `qspi_flash`, `rc_lowpass` and `usb_front_end`
  recognizers had already posed R6/R7/SW1, C2/R1, R2-R5 (needs `override`), and the RUN chain collided with
  the recognizer's R7. Render: QSPI bus, GPIO0-15 bus, bank and crystal all as drawn; `one_global_label`
  added a vertical flag across every wire-drawn GPIO net; LDO input `label` terminator put the VBUS rail
  glyph horizontally under the run (1 `wire_over_power_glyph` lethal).
* **v2** (218 s build, `override` everywhere, `sch_gd_levers={"wire_net_names": True}`, GPIO16-29 as
  labels, first locked board): `ok`, ERC 0/0, netlist exact, 0 lethals, parity 0. Declines: (a) the SS
  branch `[shunt_up R6, series SW1]` — a shunt does **not** advance the node onto its far pad's net, so
  `series SW1` was judged against QSPI_SS and declined ("SW1 has no pin on net QSPI_SS"); the whole SS
  entry then emitted nothing and the `qspi_flash` recognizer's R6/R7/SW1 stayed; (b) the RUN chain's SW2
  landed on that recognizer R7 (cascade of (a)). `wire_net_names` gave the promoter a horizontal label to
  promote, so the GPIO0-15 flags now lie along the wires instead of across them. The undrawn
  USB_CONN_DP/DM run left a per-pin label at U4.6/U4.4 that R4 (gap 2.54) sat on. Board: DRC 3 errors
  (U1/C14 and Y1/C11 courtyards, one 0.125 mm pad clearance C11↔Y1) + 11 `silk_overlap`; placer listed 9
  locked pairs whose 0.25 mm spacing envelopes touch and J1/J4 courtyards 0.3-0.6 mm past the outline.
* **v3** (145 s build): SW1 as a `place` above R6 (rot 90, pin 1 down); R4/R5 gaps 17.78/40.64; R9 gap
  25.4; 15 board nudges. Result: every chain posed, `placement.legal: true`, 0 board_score violations,
  ERC 0/0, DRC 0 errors + 10 `silk_overlap` warnings (the tool's silkscreen text, not placement), parity 0,
  137 unconnected (unrouted). One `place` "did not follow": the RUN run (row −22.86) crossed the column
  above R6, so SW1 could not stand there and was left where the placer put it (near U1.25) with BOOTSEL
  labels. Remaining tool-side cosmetics visible in the render: the two `+3V3` glyph texts on U1's
  USB_VDD/ADC_AVDD pins overlap (2.54-pitch top pins, no `draw` handle on a vertical pin), and the
  undrawn USB_CONN_DP/DM runs leave a per-pin label plus a `wire_net_names` text on the same stub at U4.
* **v4** (111 s build, final schematic): R7 at gap 12.7, R6 at gap 38.1 (past the RUN run's end), RUN run
  shortened (SW2 at 20.32, label at 25.4). All 63 entries posed, 0 drift, no "did not follow"; SW1 stands
  on R6 with a 1.27 mm wire. ERC 0/0, DRC (unrouted) 0 errors / 10 silk warnings, parity 0, lethals 0.
  Routed from here (`rp2040_min_unrouted.kicad_pcb` is the pre-route board).

## Time spent

1 h 18 min wall (`run_meta.json`: 14:38:22 → 15:55:59 local): ~30 min reading the grammar, symbol pin
geometry and footprint pads and designing both layouts; four schematic/board builds (455 s, 218 s, 145 s,
111 s) with a render-and-read loop after each; ~10 min on the board nudges; 9.6 min routing (`best` ran
all three arms; Freerouting itself 143 s).

## Honest assessment

"Agent decides the layout, tools do the mechanics" worked for the things the grammar can say: every
multi-pin part and every two-pin part on this sheet is where I put it, the two straight buses, the crystal,
the decoupling bank and the button legs read as I drew them, ERC/DRC/parity are all zero, and on the board
all 40 footprints are exactly at my coordinates with a clean route. The tool layer earned its keep on
mechanics I did not have to touch: net naming, glyphs, ERC-correct connectivity, pours, DRC with refill,
and the loud per-entry decline records that made each fix a one-line edit.

Where it fell short is legibility detail I could not reach: (a) the parity flags on wired nets and the
power-pass glyphs on vertical pins are drawn by the tool and were the main source of clutter — the grammar
has no "put this net's name here" verb and no handle on a vertical pin; (b) a dropped run leaves the router
to label the gap, so a chain that *touches* a multi-member net (USB D±, VBUS) draws less than it says;
(c) the chain model is one axis per anchor, so anything needing a vertical series element (button over a
resistor) is two entries plus a router wire. Each iteration cost 2-8 minutes of build before I could see
the sheet, so the budget went to four rounds rather than polishing; a fifth round would have targeted the
doubled USB_CONN label at U4 and the J1 GND/SHIELD glyph pile-up. The staircase for GPIO16-29 is the
one place I retreated from a layout that did draw, because the tool's parity pass made it worse than
names. On the board the agent-decided floorplan was accepted verbatim, but the routing quality is
Freerouting's, and with a 2-layer 0.4 mm QFN that is visibly machine-routed.
