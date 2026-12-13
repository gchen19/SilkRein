# afe4ch — arm E (agent decides the layout, kicad_mcp does the mechanics), claude-opus-5-5

## Final numbers (`afe4ch.kicad_sch` / `afe4ch.kicad_pcb`, routed)
- ERC (`kicad-cli sch erc --severity-all`, `erc.json`): **0 errors, 0 warnings**
- DRC (`kicad-cli pcb drc --schematic-parity --refill-zones --severity-all`, `drc.json`): **0 errors**, 1 warning
  (`silk_overlap`: U2's own Reference field over U2's silk outline. The emitter puts that text; it happens at both rot 90 and rot 270)
- Unconnected items: **0**. Schematic parity issues: **0**
- `build_project` `netlist_partition`: ok, 27/27 nets, merged=[], split=[], renamed=[]
- Router: `best` picked freerouting (0 unconnected, 0 DRC, 37 vias, 778 mm). KRT and krt_then_fr were also clean (52 vias, 722 mm)
- Board: 66 x 42 mm, 2 layers, GND pour (`generate_pours=True`, defaults)

## How the layout was expressed
**Schematic.** One sheet (`auto_split=False`). The spec copy has 35 `draw` entries, and all 35 were posed (0 declined, drift {}).
- U1 is written out per unit (U1 unit 1..5). `place` puts U1#u2..u4 in a column under U1#u1 (pitch 35.56 mm, aligned on the - pins).
- Each BAT54S goes `above` its op-amp unit, with `align` putting pin 3 in the + input's column, so the tap is a straight vertical wire.
- Per channel there are three chains, each with `override: true`, because the `opamp_noninverting` / `rc_lowpass` recognizers fire otherwise:
  - output: R4 in series, C2 shunted down, an `ADCn` label; a branch hangs R2 down from the output node.
  - - input: R3 shunted to GND, and a branch runs `to` R2.2 (`corner: vh`), so the feedback loop is fully drawn.
  - + input: a branch runs `to` the clamp pin. Then C_in is shunted down, then R_in in series, then `to J1.n` with `jog_mm` staggering (-5.08 / none / -5.08 / -10.16), so the four inputs fan into J1 as wires with no crossings.
- `captions: true` is on the input and feedback chains only. On the output chain it turned the ADC label into local text plus an extra flag.
- J1 is mirrored to the left of ch2. U2 sits right of ch2 (`align` U1.7=U2.6). J2 sits right of U2. C10 is above U2; U3 is above U2; U1#u5 is below U2, with C9 beside it.
- Power: the U3 VI and VO chains end on `label`, so the run ends on a +5V / +3V3 symbol. R17 is placed rotated, and a chain from R17.2 shunts D1 down.
- I2C pull-ups: a staircase of `shunt_up` + `gap` + `label` (R20 at 2.54 mm, R19 at 25.4 mm, R18 at 48.26 mm), so no pull-up crosses another net's wire.
- J2: chains on pins 1 and 2 end on rail glyphs.

**Board.** `afe4ch.constraints.json` has 42/42 footprints `fixed` with `lock: true`. The build used `board.size_mm: [66, 42]` and `place_board=True`, and the emitted PCB matches the constraints exactly (0 mismatches checked). The plan:
- J1 on the left edge, U1 in the centre.
- ch1 and ch2 networks left of U1 (top and bottom), ch4 and ch3 networks right of U1 (top and bottom).
- Anti-alias caps around U2 (rot 90), pull-ups next to J2 on the right edge, and U3 + LED along the top.
- The only placement change made to get a clean board was moving 2-pin parts from rot 90 to rot 0, to clear silk_overlap warnings.

## Where the tools did NOT do what my layout said
- **The first pass declined 15/31 entries**, because of recognizers. Adding `override` everywhere fixed all of them. No pose was declined after that, and nothing moved a posed part (drift {}).
- **Leftover PWR_FLAG on AIN1_F.** A PWR_FLAG remains on ch1's AIN1_F wire (`#PWR_0_AIN1_F`). It appears to be left behind by the overridden `opamp_noninverting` template marking "VIN as external input", and only ch1 gets it. I could not remove it through the spec. ERC is unaffected, but it is a visible oddity on a signal line.
- **Extra global labels I did not ask for.** `single_sheet_global_labels="one"` adds a vertical global-label flag on every bare-wire net (AINn_F, AMPn, FBn, AINn_RAW, LED_PWR). That is needed for parity 0, but it is clutter I did not choose. Turning it off would trade it for parity renames.
- **Captions are mostly the serializer's choice.** Some overlap remains: C_in's value text touches its lower lead, R3/C1 captions sit close together, and R2's "10k" lands on the feedback wire.
- **Sideways power glyphs.** A rail `label` at the end of a horizontal run comes out as a sideways glyph (the +3V3 at R17.1, the GND at J2.2). The GND at J2.2 also got its own PWR_FLAG.
- **Things I could not express:**
  - Which pin a power glyph goes on, and which way it points.
  - A clamp drawn vertically with a horizontal tap. Its tap would need a series path through it, so I drew the BAT54S horizontally above the line instead.
  - C9 / C10 decoupling is glyph-only, because there is no horizontal pin to chain from.
- **Board.** Every position and rotation was honoured. The board's look is mostly decided by Freerouting: the routing is loopy and long (778 mm on a 66x42 board), and I had no handle on it besides placement.
- **Router mechanics trap.** Routing a renamed copy (`afe4ch.unrouted.kicad_pcb`) with no matching `.kicad_pro` lost the project's netclasses and produced 12 `track_width` DRC errors. Routing the real `afe4ch.kicad_pcb` gave 0. The `best` arms also gave different via counts on reruns (32 vs 37), so Freerouting is not deterministic.

## Time
About 1 h 35 min wall (16:55 to 17:28 plus earlier reading), with no interruptions. The 16 schematic and board builds took 15-30 s each, apart from the first unposed build (146 s). Each route took about 1.5-2 min.

## Honest assessment
"Agent decides layout, tools do mechanics" worked well here. The draw grammar was expressive enough to get a schematic that reads like a hand drawing:
- four identical channels stacked in a column;
- the classic non-inverting stage with the feedback loop drawn as wires;
- the clamps tapped straight down onto the + input;
- a crossing-free wire fan-in from the connector;
- the ADC and host connector to the right, and the regulator on top.

All of that took about 6 iterations, and ERC, parity and netlist stayed clean throughout because the mechanics layer guarantees them.

The remaining ugliness is in the parts the grammar does not reach: auto-added global-label flags, caption placement, sideways rail glyphs, and one stray PWR_FLAG.

On the board, locked placement is honoured exactly, and pours plus `autoroute best` gave a clean, fully routed, parity-0 board on the first try. Route quality, though, is the router's: it is functional but not pretty, and placement was my only lever.
