# Arm E — agent layout, MCP mechanics — daq_node (89 parts / 81 nets / 4-layer)

Model: claude-fable-5-1. All layout decisions are in `make_layout.py`, which
rewrites `daq_node.spec.orig.json` (pristine brief spec; parts/nets byte-equal)
into `daq_node.spec.json` (+ `draw`, `board`, U6 per-unit) and emits
`daq_node.constraints.json`. Nothing in `.kicad_sch` / `.kicad_pcb` was
hand-edited. Build/verify drivers: `scratch/build_arm.py`, `scratch/verify.py`.

## Results (final shipped project)

Files: `daq_node.kicad_pro` / `.kicad_sch` / `.kicad_pcb` (routed) +
`daq_node.unrouted.kicad_pcb`, `daq_node.constraints.json`, `erc.json`,
`drc.json` (`kicad-cli pcb drc --schematic-parity --refill-zones --severity-all`),
`route.json` (autoroute report), `build_result.json`, `renders/`
(`schematic.png`, `schematic_300dpi.png`, `pcb.png` + per-copper-layer PNGs,
`iterations/` = every crop I looked at while iterating).

| signal | value |
|---|---|
| ERC | **0 errors, 0 warnings** (kicad-cli, `--severity-all`, project rule_severities as emitted by `build_project`) |
| netlist partition (tool's kicad-cli netlist vs spec) | exact: 81/81 nets, 0 merged, 0 split, 0 unverified pins |
| DRC errors | **0** |
| DRC warnings | 65 `silk_overlap` (ref text on a compact board), 1 `via_dangling` (USB_DM via of an unfinished net) |
| DRC unconnected | **5** after two `autoroute` passes (`route_serial.py … best`): pass 1 = Freerouting, 7 unconnected, 0 DRC (`route_pass1.json`; KRT was tried too and fab-vetoed at 13 + 22 DRC); pass 2 on that board = KRT cooperative router chosen, 5 unconnected, 0 DRC, 281 s (`route.json`). Left open: SDA, GPIO9, GPIO20, ALERT, USB_DM — all at U1's 0.4 mm QFN escape. |
| schematic parity | 4 `extra_footprint` = the 4 mounting holes (no symbol by construction); nothing else |
| draw honoured | 96 / 96 entries posed, 0 declined, 0 drift; 59 recognizer emissions retracted by my `override`s |
| board locks honoured | 89 / 89 exactly (placer score: 0 courtyard overlaps, 0 off-board; 11 "locked_overlap" notes from its inflated courtyards, 1 connector-off-edge note for J5 at 1.7 mm) |
| tool's lethal scan on the shipped sheet | 0 visual-short, 1 wire-on-body (1.9 mm along the LDO body edge) |
| routed copper | 2392 mm track, 121 vias, 4 layers, GND pour on F.Cu + In1.Cu plane (zones ship as outlines, refilled for the DRC run) |

Shipped board = the v8 build's own `.kicad_pcb` routed twice through the
wrapper (a pass-2 queued on the earlier v3-build route was cancelled so the
shipped files all come from one build; `daq_node.unrouted.kicad_pcb` is the
v8 board as emitted).

Iteration history (each build = `build_project(place_board=True, generate_pours=True,
pour_thermal=False, auto_split=False)`, kicad-cli ERC/DRC with `--severity-all`):

| build | wall | draw declined / drift | ERC err/warn | visual-short / wire-on-body (tool's lethal scan) | board locked-overlaps (placer's inflated courtyards) |
|---|---|---|---|---|---|
| baseline (no draw, no constraints, auto placer) | 2442 s | n/a | — | 10 / 18 | 0 (HPWL 2994 mm) |
| v1 (first draft chains) | 980 s | 4 / 0 | — | 5 / 2 | — |
| v2 | 171 s | 3 / 0 | 0 / 0 | 3 / 1 | 46 |
| v3 | 127 s | 0 / 0 | 0 / 0 | 2 / 1 | 11 (HPWL 1832 mm) |
| v4 (v3 gaps + 3 pinned levers: label_outward_justify, power_glyph_avoid_body_overlap, derake_body_ride) | 1404 s | 0 / 0 | 0 / 0 | 1 / 3 (two NEW wire-on-body at the LDO) | 8, and a 1 mm SW2 nudge of mine made 2 real courtyard overlaps |
| v5 (v4 gaps, no levers, board back to v3) | 123 s | 0 / 0 | 0 / 0 | 2 / 1 | 11 |
| v6 (C4 placed not chained; SW1 moved next to SW2; D1 left of a turned R9) | 118 s | 0 / 0 | 0 / 0 | **0 / 0** | 11 |
| v7 (v6 + `label_outward_justify` only; U4 gap 35.56) | 230 s | 0 / 0 | 0 / 0 | 0 / 1 (1.9 mm along the LDO edge) | 11 |
| **v8 (shipped: v7 + USB chains gap 10.16)** | 214 s | 0 / 0 | 0 / 0 | 0 / 1 | 11 |

Routing: v3 board pass 1 (Freerouting) 7 unconnected / 0 DRC; v8 board pass 1
(Freerouting) 7 / 0; v8 pass 2 (KRT) **5 / 0** — shipped.

The board side was byte-identical from v3 through v8 apart from one hidden
`Subsystem` F.Fab property that moved between footprints when the schematic
changed (same geometry), so the v3 board was routed while the schematic
iterated; that pairing showed up as one `footprint_symbol_field_mismatch`
parity item, which is why the v8 board was routed again for the shipped files.

ERC reads 0/0 with the project's `rule_severities` as written by `build_project`
(it suppresses the cosmetic families; `--severity-all` was passed). The 4
schematic-parity items are the four mounting holes (`extra_footprint`), which
have no symbol by construction. `silk_overlap` warnings are reference text
colliding on a compact board (cosmetic, not errors).

## How the layout was expressed

### Schematic (one flat sheet — see "What the tools would not do")

Reference frame: U1 (RP2040) is the leader every `place` chain resolves to.
Every `draw` entry carries `override: true` (the premise of the arm: the
recognizers/levers are to be overridden, not relied on). 95 entries: 49
`place` (every multi-pin part + every passive that is not on a chain), 46
chains (of which 21 are bare `[{"label": true}]` = "this pin connects by name").

| region | expression |
|---|---|
| GPIO headers | `place J3 right of U1, align pin:U1.2=J3.1` so GPIO0..15 land row-for-row on J3.1..16 (straight wires); `place J4 below J3` in the same column. GPIO16-21/24/26-29 + RUN to J4 forced to labels because J3's four power pins sit on exactly those rows. |
| QSPI flash | `place U2 left of U1, mirror y, align pin:U1.52=U2.6` — the six QSPI rows coincide exactly (SS/CLK/SD0..3 all straight). Gap 25.4 so U2's VCC glyph stays out of the USB rows. |
| Decoupling | C5 `below U1` then C6..C17 chained `left` (3V3 glyph up toward the MCU, GND down), the 1V1 trio (C11-13) after a wider gap. |
| Crystal | `place Y1 left of U1, rotation 270, align pin:U1.20=Y1.1`; chains `U1.20 → gap, shunt_up C1, to Y1.1` and `U1.21 → series R1, shunt_down C2, to Y1.3`. (C1's GND points up: XIN/XOUT rows are 10.16 mm apart and a cap + glyph needs 12.7.) |
| RUN / BOOTSEL / SWD | RUN chain `gap 12.7, shunt_up R8, label` (SW2 + J4.14 by name). R7 / R6 (rot 180 so the BOOTSEL pad is on top) / SW1 placed as a group above U2. J2 under J1 (mirrored, labels), SW2 right of J2 (rot 270 → GND down). |
| USB | `U1.47/46 → gap 5.08, series R4/R5, label`; J1 61 mm left of U2; U4 right of J1 (`align pin:J1.B6=U4.1`); CC pull-downs `series R2/R3` off J1.A5/B5 at staggered gaps; `J1.A4 → gap 15.24, series D3`. |
| Power row | J5 (mirrored) 61 mm above J1; U5 right of J5 aligned on the VIN row; VIN chain `shunt_down C20, C21, branch[to U5.2, to U5.3]` (the branch wires EN too, so the net is *claimed* and drawn as one run); `U5.6 → shunt_down C23`; `U5.4 → label` (PWR_GOOD); SW chain `shunt_up C22, series L1, gap 25.4, shunt_down C24, C25`; BOOT chain `to C22.1 corner vh` (vertical then horizontal onto the bootstrap cap); FB chain `gap 22.86, shunt_down R21, series R20`; U3 right of U5 on the same row; `U3.3 → shunt_down C3`; `U3.2 → shunt_down C4, series R10, series D2`; R9 under R10, D1 right of R9 (mirrored so the anode faces R9). |
| Analog | U6#u1 right of J3 aligned on J3.1's row, u2..u4 stacked `below` (gap 20.32), u5 + C40 under them; J6 (mirrored) 61 mm left of u1; per channel: clamp diode `place left of unit, gap 7.62, align pin:+in=D.3` (puts the COM tip on the input run), input chain `gap 10.16, shunt_down Cin, branch[[series Rin gap 10.16, label],[to D.3]]`, feedback chain `gap 2.54, shunt_down Rgnd, label`, output chain `shunt_down Rfb, series Rout, shunt_down Cout, label`; U7 right of u2, C41 right of U7, pull-up bank R50/R51/R52/R22 above U7. |

### Board (`daq_node.constraints.json`: 89 entries, every one `x_mm/y_mm/rotation_deg/layer, lock: true`)

100 × 65 mm, origin top-left, four 3.2 mm mounting holes. Hand-computed from
the footprints' courtyards/pads (KiCad CCW rotation): U1 at (50, 32) with the
0603 decaps ringed 2–3 mm off each QFN side, pad 1 toward the pin; U2 + C17
above U1; crystal + load caps straight under XIN/XOUT; USB-C on the top edge
(opening outward) with U4/R4/R5/R2/R3 between it and U1, D3 beside VBUS; the
12 V → 5 V chain J5 (left edge) → C20/C21 → U5 → C22/C23/L1 → C24/C25 → C3 →
U3 → C4 left-to-right at mid-height; J3 (GPIO0-15) along the bottom edge
under U1's left/bottom pins, J4 (GPIO16-29) along the right edge; op-amp U6
bottom-right with the four channels as 2.2 mm-pitch passive columns on both
sides of it and the clamp diodes in the outer columns; U7 + pull-ups + C41
between SW2 and J3; J2 (SWD) and J6 (analog in) on the bottom edge.

The placer honoured every lock exactly (0 drift; the emitted `(at …)` values
are my numbers) and reported its disagreements in `board_score`: 46 → 11
"locked_overlap" entries (its routing-channel-inflated courtyards touching;
KiCad's own courtyard DRC reports none) and connector-off-edge keepouts until
I moved the headers to within 1 mm of the edge.

## What the tools would NOT do / could not express

1. **No hierarchy with a multi-unit part.** U6 (MCP6004) must be given in the
   per-unit form, and `build_project` raises `NotImplementedError` (SR-229 v1)
   for multi-unit parts on a hierarchical design. So the 89-part design is one
   A2 sheet; the `"sheet"` key was not usable.
2. **A chain only draws nets it fully wires.** Segments on a net the chain
   merely touches are dropped (parts stay where the chain put them, the router
   redraws the net). This is why +5V after L1 is three rail glyphs instead of
   my drawn run, VBUS is label-drawn (J1's four stacked VBUS pins + U4.5 are
   unreachable from one chain), and why VIN needed a `branch` with two `to`s
   to also reach EN.
3. **Chains cannot anchor on vertical pins** (every top/bottom power pin), so
   decoupling banks and pull-ups are `place`d, never chained; and **a shunt
   does not move the node**, so a feedback resistor from the output back to
   the inverting input cannot be drawn as one chain — the FB nets end on
   `label` (R31.2 etc. carry a per-pin label). `series`/`shunt` refuse 3-pin
   parts, so the BAT54S clamps are `place`d with `align` + a `to`.
4. **Declines actually encountered** (all loud, all fixed by my gaps, none by
   the tool): v1: R1 over SW2.1, R8 pad on SW1.1, R2 over U2.8, R21 over C25.2;
   v2: U4 pin tips on U2.3 (would short QSPI_SD2/USB_CONN_DP — the gate
   caught a layout error of mine), R2 over U2.8, the FB run through C24.
   v3/v4: 0 declined, 0 drift. A declined `place` strands the part at the
   sheet edge rather than falling back to the auto placer.
5. **Things placed by the tool, not me, on the shipped sheet:** all power
   glyphs (position/side chosen by the power pass — the residual
   `power_glyph_on_body` items are its choices), all label text positions and
   justification, every Reference/Value caption (I did not opt into
   `captions`), and the `single_sheet_global_labels="one"` promotion, which
   adds one global label per bare-wire net so PCB/schematic net names agree:
   36 such labels landed on this sheet and the tool's own eyeball lex says it
   made the sheet worse ([10,74,178,307] → [10,76,245,341]) — kept because
   parity is a deliverable here.
6. **Recognizers fought back as designed:** `decoupler`, `qspi_flash`,
   `opamp_noninverting`, `rc_lowpass`, `usb_front_end`, `led_indicator`,
   `i2c_pullup_pair` all fired; `override: true` retracted them per net (46
   retractions, 13 partial). Without `override` my poses would have declined.
7. **Board:** `lock: true` is exact; the placer does nothing else useful with a
   fully-locked board except score it. No way to express "keep this pad
   facing that pin" beyond choosing the rotation myself.
8. **Cost:** a bare build of this spec is 41 min (one sch_gd pass above the
   30-part lever gate); a fully-posed build is ~2–3 min because posed nets
   skip the router. Pinning the three repair levers in v4 made the build far
   slower again (see table).

## Time spent

Start 18:07, see `run_meta.json` for the end. Roughly: 35 min reading the
grammar, constraints loader, symbol pin geometry and footprint courtyards and
writing the first full layout (`make_layout.py`, 96 draw entries + 89 board
poses); 8 schematic build/inspect iterations at 2–4 min each (plus one
41-min baseline and one 23-min lever experiment, both run in the
background); the rest waiting on the shared Freerouting lock and routing.
The layout *thinking* was the cheap part; most elapsed time was build
latency and reading renders.

## Honest assessment

What worked: the `draw` grammar can carry a complete, intentional layout for
an 89-part board — every part's sheet position is mine (0 drift, 96/96
honoured in the shipped build), every footprint's board pose is mine
(locked, honoured exactly), and the tool layer did deliver the mechanics:
ERC 0/0, netlist partition exact every build, pours, DRC parity (modulo the
four holes), and a correct-by-construction netlist I never touched. The
schematic is organised the way I would draw it by hand (power row on top,
USB → flash → MCU → headers left to right, four identical analog channels in
a column, decoupling bank at the bottom), and the tool's own lethal scan on
the shipped sheet is 0 visual-shorts / 1 cosmetic wire-on-body vs 10 / 18 for
the same spec through the automatic placer.

What it cost: the grammar is relative and chain-shaped, so expressing a
layout is a geometry exercise done in my head from library pin tables —
I had to read every symbol's pin coordinates and every footprint's courtyard
to choose gaps, and roughly half of my iterations were fixing collisions the
engine refused loudly but could not resolve (a declined `place` strands the
part at the sheet edge). Several things I wanted are simply not sayable:
a hierarchy with a multi-unit part, a feedback resistor as one chain, a
drawn +5V run through the output caps (unclaimed net ⇒ dropped), chains off
vertical pins. And the finish is not mine: glyph positions, label text
placement/justification, captions and the 36 promoted global labels are the
tool's, and they are where the remaining clutter is (promoted labels on the
QSPI pins, "+5V"/ref text collisions, a BUCK_VCC label through C23). The one
lever I pinned (`label_outward_justify`) fixed a real defect class but every
other lever I tried cost 10× build time and made things worse.

Net: "agent decides layout, tools do mechanics" produced a schematic I would
be comfortable reviewing and a board whose floorplan is deliberate, for about
2 h of agent time and ~10 builds — clearly better than the automatic placer
on this spec, but the expressiveness ceiling (relative poses, no absolute
sheet coordinates, label/glyph placement out of reach) is what bounds the
result, not the agent's layout judgement.
