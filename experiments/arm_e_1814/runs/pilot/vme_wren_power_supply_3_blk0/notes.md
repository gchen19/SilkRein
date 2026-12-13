# Arm E — vme_wren_power_supply_3_blk0 (TPS51200 DDR VTT regulator, 11 parts)

## Final result
- **Parity:** exact. matched 7 / total 7, extra 0.
- **ERC:** no errors (`erc_errors: {}`).
- **Poses:** all 3 `place` entries and all 8 chains were posed; none were declined. Every part landed at the
  coordinate the spec asked for. I checked this against the emitted `.kicad_sch`: IC24, R125, R134, C126, C132,
  C133, C134, C135, C136, C140 and R127 all sit exactly where the frame arithmetic puts them.
- Final spec = `d9` of my iterations. Build: `build/vme_wren_power_supply_3_blk0.kicad_sch`. Render:
  `build/vme_wren_power_supply_3_blk0.png`.

## How the layout is expressed
The IC sits in the middle. Inputs go on the left, the VTT output on the right, and GND glyphs point down.
- `place IC24` (relative to the sheet, left, rotation 0).
- `place R134`: right of IC24, horizontal (rotation 180), `align pin:IC24.5=R134.2`. It sits on the VOSNS row, 45.72 mm out.
- `place R125`: left of IC24, horizontal (rotation 180), `align pin:IC24.1=R125.1`. It sits on the REFIN row, 86.36 mm out.
- Left side, chains written first:
  - `IC24.10 → label` gives P3V3.
  - `IC24.7 → C132 shunt_down → label` gives the P3V3 decoupling cap on EN.
  - `IC24.1 → C136 shunt_down → R127 shunt_down → to R125.1` draws the REFIN filter cap and the lower divider leg.
  - `IC24.2 → label` gives P1V2.
  - `R125.2 → C135 shunt_down → label` puts the P1V2 input label and the VLDOIN cap at the top of the divider.
- Right side:
  - `IC24.6 → C140 shunt_down` for REFOUT.
  - `R134.2 → C126 shunt_down → to IC24.5` for VOSNS.
  - `IC24.3 → branch[[C133 shunt_down, C134 shunt_down, label], [to R134.1]]` for the VTT output caps and the VTT label, with a drop into R134.
- Gaps are about 30 mm between vertical caps. They have to be that large because every Value is a roughly 27 mm
  part-number string, and if the caption boxes overlap, `decoupler_decollide` moves the posed caps.
- Every shunt needs `drop_mm: 7.62` (see below).

## Where the tools did NOT do what the spec said
1. **Shunt drop is off by half a span for pin-1-origin symbols.** These library symbols put the origin on pin 1,
   not the body centre. `PoseFrame.place` treats the origin as the centre, so the default drop left each cap
   straddling the node row, with the wire running through its body. My workaround was `drop_mm: 7.62` on every
   shunt.
2. **A `to` that targets the anchor's own part always declines.** For example, `IC24.5 → … → to IC24.3` fails with
   "posed wire crosses foreign pin tip IC24.5". The target's other pins are treated as foreign, and that includes
   the anchor tip itself.
3. **A part can be adopted by `to` only once.** A second `to` into the same part (IC24 from two chains), or a `to`
   into a part an earlier chain posed, silently retracts the earlier chain's net (`partially_retracted`). The net
   then goes back to the router, which drew loops.
   - The four IC↔resistor nets (REFIN, P1V2, VOSNS, VTT) can therefore only be wired three at a time.
   - I let **P1V2 render as labels**: one at the VLDOIN pin, and separate labels at R125.2 and C135. The wire I
     posed between R125.2 and C135 was dropped, because a net that no single chain claims is re-rendered as a
     label per member.
4. **Posed wires were removed after posing.** `routing repair nudge_off_track inter_net_wire_overlap` ("rerouted
   off a shared different-net track") followed by `connectivity floating_pin` removed three posed segments:
   - the `to R125.1` stub;
   - the `to IC24.5` run;
   - the C133→C134 run.

   It then re-joined them with detours: a loop over the top of the IC for REFIN, a 2.54 mm jog on VOSNS, and a
   loop over the top for C134. I could not find which "different-net track" it meant; I placed no other wire on
   those rows. Changing `corner` (`hv`/`vh`) made no difference. **This is the main visual defect in the final sheet.**
5. **PS_POR_B chain:** `IC24.9 → label` was reported as posed and claimed, but no label was drawn, and ERC reported
   `pin_not_connected`. Leaving the pin to the router gave a correct label, so the final spec omits that chain.
6. **Labels on multi-member nets.** A chain-end `label` on VTT sometimes shipped vertical or was moved
   (`label_slide`, `pwr_flag named`). In the final sheet the VTT name sits on the detour wire above the sheet.
7. **Captions.** `captions: true` improved the internal lex, with HARD going from 10 to 0. But the render then had
   Value strings overlapping other captions (C136/R127, R134/C133), so I did not use it.
8. **Recognizer parts can make a later chain decline.** A decoupler-recognizer cap that a later chain would
   re-pose still blocks an earlier chain (for example "crosses foreign pin tip C136.1" on the right side). Chain
   order matters: chains that re-pose recognizer parts must come first.
9. **Resistor captions also cause wire reroutes.** The `pin_text_escape` hygiene pass reroutes runs that pass
   near pin text, which I cannot control from the spec.

## Build iterations
There were 17 builds in total:
- 1 baseline with no `draw`;
- 12 layout variants (d1–d11, plus a `corner` retry);
- 3 re-runs of the same spec with extra diagnostics capture;
- 1 final rebuild.

Most of the effort went into reverse-engineering tool behaviour (items 1–4), not into choosing the layout.

## Honest assessment
The parts and their positions are fully mine and were honoured exactly:
- the divider and its REFIN cap on the left;
- the decoupling caps next to their pins, hanging down to GND;
- the output caps and sense resistor on the right;
- signal flow from left to right.

The drawing is still clearly worse than the placement. Three nets carry long detour loops over the top of the
IC, which were added after posing by the overlap and floating-pin repairs. P1V2 is shown as three labels instead
of one wire. The long Value strings force a very wide sheet (about 250 mm).

ERC and parity are clean, so nothing is electrically misleading. But an engineer would read the loops as
sloppy. With the `to`-adoption limit (item 3) and the post-pose wire removal (item 4) fixed, this spec would
draw the intended clean layout.

On cost, the circuit is small but the work took about 45 minutes, mostly spent diagnosing the grammar's failure
modes, not deciding the layout.
