# rp2040_min — arm E (agent layout, MCP mechanics) — claude-opus-5-5

## Final numbers (board: placement b1, full build, `iter/fb1`)

| check | result |
|---|---|
| ERC (`kicad-cli sch erc --severity-all`) | **0 violations** (0 errors, 0 warnings) |
| `core.verify` erc_completeness | clean, 0 net merges |
| DRC (`kicad-cli pcb drc --schematic-parity --refill-zones --severity-all`) | **0 errors**, 28 warnings (27 `silk_overlap`, 1 `via_dangling` on USB_DM at R5.1) |
| unconnected | **1** — U1 pad 22 (IOVDD, +3V3) is not connected to the rest of +3V3 |
| schematic parity | **0** |
| build_project `netlist_partition` | checked, ok, 55/55 nets, 0 merged, 0 split |
| build_project `lethal_visual_short` | **1** (`wire_over_power_glyph`: the GND stub of J3.18 runs across the VBUS PWR_FLAG the tool put on J3.19) |
| build_project `lethal_wire_on_pin` / `lethal_wire_on_body` | 0 / 0 |
| draw entries | 63 written, 63 posed, 0 declined, 0 drift (the result also lists 51 `stretched` notes: nets I deliberately left as names across the sheet) |
| board placement | 40/40 footprints locked from `rp2040_min.constraints.json`, `legal: True`, 0 courtyard overlaps, outline_fit ok, 62 x 36 mm |

Files: `rp2040_min.kicad_pro/.kicad_sch/.kicad_pcb` (routed), `rp2040_min.spec.json` (spec + `draw` + `board.size_mm`),
`rp2040_min.constraints.json`, `erc.json`, `drc.json`, `route.json` (autoroute result), `render_sch.png`,
`render_sch_crop.png`, `render_pcb.png`, `render_pcb_F_Cu.png`, `render_pcb_B_Cu.png`.
Generators (the layout decisions live here, hand-authored): `gen_spec.py` (schematic `draw`), `gen_board.py` (board poses).
`iter/` holds every intermediate build, render and routing attempt I looked at.

Build call: `build_project(spec, dir, 'rp2040_min', preserve_edits=False, auto_split=False,
sch_gd_levers={'label_outward_justify': True}, place_board=True, generate_pours=True, pour_thermal=False)`,
then `route_serial.py <pcb> <pcb> best`.

## How the layout was expressed

**Schematic** — one sheet, 63 `draw` entries, every one of the 40 parts posed by an entry (U1 is the root the rest hang off):

* 22 `place` entries: U2 (mirrored, left of U1, `align pin:U1.56=U2.1` so the six QSPI rows line up), J3 (right of U1,
  `align pin:U1.2=J3.1` so GPIO0-15 are 16 straight wires), J4 (right of J3), J2 (below J4), a decoupling bank above U1
  (C14 aligned on VREG_VIN, nine 3V3 caps chained `left` of each other, C11 aligned on DVDD with C12/C13 `right`),
  J1 above the leftmost cap, U4 and U3 to its right, Y1 left of U1 on the XOUT row, SW1 left of R6.
* 41 chains: RUN (`shunt_up R8`, `shunt_down SW2`, `label`), QSPI_SS (`shunt_up R7`, `shunt_up R6`, `to U2.1`), five
  QSPI `to` wires, the crystal loop (`U1.21 -> series R1 -> shunt_down C2 -> to Y1.3`, then
  `Y1.1 -> shunt_down C1 -> to U1.20 corner vh`), GPIO25 -> R9 -> D1, 16 x `to J3.n`, CC1/CC2 -> R2/R3,
  `U4.6/U4.4 -> series R4/R5 -> label`, `U3.3 -> shunt_down C3 -> label` (VBUS), `U3.2 -> shunt_down C4 -> series R10 -> series D2`,
  and short `gap + label` stubs on left-facing pins (U1 USB/SWD pins, J2, U4.1/U4.3, J4.17).
* One per-part annotation: `"subsystem": "RP2040 minimal board"` on every part, only to replace the auto-generated box
  title `subsystem_2`. Refs, symbols, footprints, values and nets are untouched. No multi-unit expansion was needed.
* One pinned lever: `label_outward_justify` (not a search; it fixes label text being drawn inward over left-facing pins).

**Board** — `gen_board.py` writes a `fixed` entry (`x_mm, y_mm, rotation_deg, lock: true`) for all 40 footprints, from
pad-level arithmetic: U1 rotated 270 so GPIO0-11 face the J3 row (top edge) and GPIO18-29 face the J4 row (bottom edge),
QSPI/USB/regulator pins face right (flash, ESD, 27R, LDO, USB-C on the right edge), crystal/SWD/RUN face left
(crystal, SWD header and RUN button on the left). Decaps radial at the corners / beside their pins.

## Where the tools did NOT do what the layout said

Schematic:
* `series` cannot take the 4-pin crystal (`'Y1' is not a placed 2-pin part`) — the whole 8-step crystal chain declined.
  Workaround: `place` Y1 and end two chains on it with `to`.
* `place SW1` declined first time: the `qspi_flash` recognizer already drew it; needed `override: true`.
* **A chain does not draw wire on a net it does not fully reach.** `J1.A4 -> C3 -> to U3.3` reported `posed` but VBUS shipped
  as three labels, no wire; same for +3V3 off U3.2 (each part got its own glyph). The parts stand where I put them, the
  connection does not look like what I drew. Ending on `label` keeps the run (used for VBUS at U3.3).
* A chain that only *touches* a net gets per-pin labels on top of its wire: U4.6-R4 and U4.4-R5 each carry two
  `USB_CONN_Dx` names on one short wire. I could only make room for them (38/51 mm gaps), not remove them.
* **`label` on a power-glyph rail renames the net**: `gap + label` stubs on J3.17/J4.15 (+3V3) made KiCad name the net
  `/+3V3`; `netlist_partition` still said ok, ERC was clean, and `--schematic-parity` returned 28 `net_conflict`s.
  Removed; +3V3 on the headers is back to the generic glyph.
* Things I could not express at all: where the "one global label per net" flag lands (it sits vertically on CC1, CC2,
  GPIO25, LED_STAT, XIN, XOUT, BOOTSEL wires — my choice would have been inline), where Reference/Value captions go
  outside `captions: true` (C5's ref drifted), where the PWR_FLAG goes (the one visual-short finding), and the shape of
  the GND/+3V3 glyphs on J3.17-20 / J4.15-18 (three stub lengths tried; J3.19 is left to the generic pass because every
  variant put a GND glyph on the VBUS name or on +3V3).
* Without the lever, per-pin labels on left-facing pins (J4, J2, U4, U3.3) were drawn inward across the pin numbers.

Board:
* Every locked pose was honoured exactly (0 moved). The only complaint was mine: J1 0.06 mm past the edge, fixed by 0.1 mm.
* **`schematic=False` boards are not byte-identical to a full build's** (the docstring says they are): they lack the
  `Subsystem`/`Role` footprint fields and the two `unconnected-(J1-SBUx)` pad nets, so a board-only build paired with the
  full-build schematic gave 42 parity items. The final board is from a full build.
* Routing is where the layout stopped being mine. Same wrapper, `best` engine, four placements, five runs (the final board is the fourth row):

  | placement | build | unconnected | notes |
  |---|---|---|---|
  | b1 (first layout) | board-only | 1 | U1.22 (+3V3) |
  | b2 (crystal turned, C7 in front of pin 22) | full | 4 | U1.33 +3V3, U1.23/45 +1V1, GPIO23 — a completely different fan-out |
  | b3 (b1 + R1 moved 1.1 mm) | full | 2 | U1.22 +3V3, U1.50 +1V1 |
  | b1 | full | 1 | U1.22 (+3V3) |
  | b5 (decaps re-ordered to match pin order on the left and right of U1) | full | 1 | U1.22 now connects, U1.10 (+3V3) does not; plus 1 `courtyards_overlap` DRC error C8/C12 — my arithmetic (1.40 mm pitch on a 1.46 mm courtyard), which the build still reported as `courtyard_overlaps: 0, legal: True` |

  Small placement moves flip Freerouting into a different solution; my "obvious" local fix (b2) made it worse.
  Silk reference text (27 `silk_overlap` warnings) is placed by the emitter and not reachable from the spec.

## Time

Wall clock 2026-10-06T16:30:07-07:00 -> 2026-10-06T19:09:52-07:00 (160 min). Roughly: 25 min reading the grammar/docstrings, symbol and footprint pin
geometry and the baseline build; ~35 min of schematic iteration (11 builds of ~1 min each, several in parallel);
~15 min of board arithmetic; the rest — well over an hour — waiting in the shared Freerouting queue
(each `best` route is ~10 min of wall, ~65 s of it Freerouting, and the queue was 3-5 deep).

## Honest assessment

* **Schematic: this worked well.** One baseline look, then four real iterations took the sheet from a scattered
  auto-placement to a conventional drawing: USB/power block top-left, decoupling bank, MCU centre with flash and crystal
  wired on the left and the GPIO header wired on the right. 63/63 entries honoured, ERC 0, parity 0. The grammar let me say
  almost everything about *where parts go*; what I could not say is about *annotation* (global-label flags, captions,
  power glyph shapes, PWR_FLAG), and that is where the remaining ugliness is. The page is A3 with the drawing using
  about half of it; paper size was not mine to choose.
* The loud-decline contract is real and useful. The two silent problems were not declines: wire silently not drawn on a
  partially reached net, and a label silently renaming +3V3 (only `--schematic-parity` showed it).
* **Board: placement mechanics are exact, routing outcome is not in my hands.** Locked poses, pours and the outline came out
  exactly as specified in a 1-second build. But the result is graded on a Freerouting run I can only influence by moving
  parts, at ~10-30 min per attempt in a shared queue, with chaotic response. The final board has DRC 0 errors and
  **one unconnected power pin (U1.22, +3V3)** — it is not a finished board; five routing attempts over four placements never reached 0, and I stopped at the time budget rather than keep rolling.
* The layout itself is a reasonable Pico-style floorplan but not a careful one: decaps are 2-4 mm from their pins rather
  than tucked against them, there is no 3V3 pour, and the USB pair is not length/impedance controlled.

Note: `gen_board.py` in this directory is the b1 (final) placement; `iter/gen_board_b2.py`, `_b3.py`, `_b5.py` are the other attempts.
