# Arm E — agent layout, MCP mechanics — afe4ch (claude-fable-5-1)

## Final numbers
(filled in below under "Results")

## How the layout was expressed

Everything comes from two files I author (`make_spec.py` regenerates both):

* `afe4ch.spec.json` — the given spec with (a) `U1` expanded into the per-unit form
  (`unit` 1..5, unit 5 = supply pins 4/11), (b) `board.size_mm = [50, 40]`,
  (c) a 33-entry `draw` list that poses EVERY schematic part:
  * 16 `place` entries: U1#u2/#u3/#u4 stacked below U1#u1 (ink gap 33.02 mm);
    each BAT54S above its channel's op-amp with `align pin:U1.<+in>=D.3` so the
    COM pin sits on the + input's column; U2 right of U1#u2 (gap 45.72,
    `align pin:U1.7=U2.8`); J1 left of the stack, mirrored so the pins face
    the channels; J2 right of U2 (`align pin:U2.9=J2.3`); the power row above
    channel 1: U3, then D1, U1#u5, C9, C10 chained `right` of each other.
  * 17 chains (`override: true` on all, `captions: true` on the channel legs):
    - output leg per channel, anchored on the op-amp output:
      `gap 5.08 -> branch[[series Rout, gap, shunt_down Cout, label], [shunt_down Rfb]]`
      (claims AMPn, draws ADCn as a run + one label, hangs the feedback R off the output node);
    - feedback leg, anchored on the - input:
      `gap 5.08 -> branch[[gap 5.08, shunt_down Rg], [to Rfb.2]]`
      (`to` draws the feedback wire under the body into the hanging R — FBn claimed, 0 labels);
    - input leg, anchored on the + input:
      `branch[[gap 15.24, shunt_down Cin, gap 5.08, series Rin, label], [to D.3]]`
      (claims AINn_F incl. the clamp COM; AINn_RAW becomes J1-pin + R-pin labels);
    - I2C pull-ups: `gap G, shunt_up R, label` on U2.2/U2.10/U2.9 with G = 2.54/12.7/22.86
      so no leg crosses another bus run;
    - LDO caps: `gap 5.08, shunt_down C, label` on U3.3 (ends on the +5V glyph) and U3.2 (+3V3 glyph);
    - LED: `series R17, gap 2.54, label` on D1.2 (ends on the +3V3 glyph).
* `afe4ch.constraints.json` — a `fixed` entry with `lock: true` for all 42 footprints
  (origin top-left, 50 x 40 mm). Plan: J1 on the bottom edge (pins 1,2 under the
  left bank, 3,4 under the right bank), U1 centred with its two channel banks on
  either side (column A: feedback R + input C + V+ decoupler in a 2.1 mm-pitch
  stack beside the pins; column B: input R + BAT54S with COM facing inward),
  U2 directly above U1 (AIN0/1 on its left face U1's left-bank outputs, AIN2/3 on
  its right), the ch1/ch4 anti-alias RCs vertical between U1 and U2, the ch2/ch3
  RCs beside J1 feeding up the board flanks, the LDO/J2/LED/pull-ups in the top-right
  corner (+5V enters at J2.1 next to U3's VI, +3V3 leaves the tab toward C12, the
  pull-ups and U2's VDD). Built with `place_board=True` (all 42 reported as
  `locked_anchors`), `generate_pours=True, pour_thermal=False`, `auto_split=False`,
  `preserve_edits=False`. Routing: `route_serial.py ... best` (Freerouting), nothing else.

## Where the tools did not do what the layout said

* **Nothing was declined and nothing drifted.** All 33 `draw` entries report
  `posed`, `draw.drift == {}`, `pipeline_runs == 1`; all 42 constraints appear
  as `locked_anchors`, `placement.legal == True`, board score (0,0,0,0).
* Things the tools added that I did not ask for (mechanics, as intended):
  - `single_sheet_global_labels="one"` promoted 24 nets and ADDED 12 global
    labels (AIN2..4_F, AMP1..4, FB1..4, LED_PWR) at pin tips so the PCB net names
    match the schematic. They are drawn vertical at the nodes (e.g. "FB1" below
    the feedback node, "AMP1" between the op-amp output and R2). Legible, but
    they are not where I would have put a name, and I could not steer them.
  - A `PWR_FLAG` landed on channel 1's `AIN1_F` run (the other three channels
    got none). The `opamp_noninverting` recognizer fired on U1#u1 and "kept"
    AIN1_F through the retraction; the flag seems to ride that. ERC-clean, but
    a flag on a signal net is odd and I had no knob for it.
  - Captions: with `captions: true` the posed R/C captions are mostly good; R3's
    ref/value sit beside C1's caption (crowded, not overlapping). Without
    `captions` (build 1) R1's "10k" overlapped C1's "100nF" — so the opt-in
    was needed. The op-amp unit captions for U1B/U1C land left of the body next
    to the pin numbers; U1E's "MCP6004" lands far left of its body. Tool's call.
  - The inputs ended on `label` after `series Rin`, which (by the SR-1857 rule)
    makes the WHOLE net label-rendered: J1 pins 1-3 carry plain local labels
    while J1.4 got the promoted global flag — functional, slightly inconsistent.
  - 31 `silk_overlap` DRC warnings: value/ref silk texts collide on the board
    (e.g. "10k 10k 4.7k 4.7k" around R18-R20/C12, "100nF" across U2). Silk
    text placement is not reachable through the constraints file.
* Things I could not express:
  - U2 centred BETWEEN units 2 and 3 (align only levels a pin pair; I settled
    for `pin:U1.7=U2.8`, which puts U2 12.7 mm below unit 2's row).
  - Where the "one" global labels go.
  - The per-pad "which pad faces what" on the board is only via rotation —
    fine for 2-pin parts, but a SOIC's pinout still forces ch1/ch2 to the left
    and ch3/ch4 to the right of U1, and the router pays for it with the long
    flank runs for AIN3/4_RAW and ADC2/3.
* Iterations: 3 builds (~45 s each). Build 1 -> fixed 15 spacing-envelope
  nits (0603 pitch 2.0 -> 2.1, RC legs vs the columns, C12 vs U3, J2 within
  1 mm of the edge) and the schematic caption/crowding issues; build 2 ->
  widened the power-row gaps; build 3 = final. One route (127 s, no waiting).

## Results (final)

* ERC (`erc.json`, `--severity-all`): **0 errors, 0 warnings**.
* DRC (`drc.json`, `--schematic-parity --refill-zones --severity-all`):
  **0 errors**, 31 warnings (all `silk_overlap`), **0 unconnected**, **0 parity**.
* Netlist partition: exact (27 nets, 115 pins compared, 0 merged/split/renamed).
* Routing: Freerouting, 234 segments (223 F.Cu / 11 B.Cu), 30 vias, 498 mm
  track, 1 GND zone (B.Cu, filled; `track_visibility.fraction` 0.958 with the
  pour at alpha 0.35). Board 50 x 40 mm, 2 layers.
* Lethal families: wire_on_pin 0, visual_short 0, wire_on_body 0.

## Time spent
45 min wall (12:44 -> 13:29 local, `run_meta.json`): reading the grammar /
constraints loader / symbol+footprint geometry ~12 min, designing and writing the
layout ~15 min, 3 build+render+inspect cycles ~10 min, route (127 s) + DRC +
renders + notes ~8 min.

## Honest assessment
"Agent decides layout, tools do mechanics" worked well here. The draw grammar
was expressive enough to pose all 42 parts and draw every channel the canonical
way (clamp above the input node via `to D.3`, feedback wire under the body via
`to Rfb.2`, RC legs as runs ending on one label), and the engine honoured all
of it first time — no declines, no drift, netlist exact, ERC clean. The board
side was equally direct: 42 locked anchors, legal first time apart from
sub-0.1 mm² spacing-envelope nits that the report named precisely; the router
then closed every net with a clean DRC and an almost-unbroken ground pour.
The cost is that the agent has to do real geometry: reading pad/pin tables,
computing courtyard clearances by hand, and knowing KiCad's rotation
convention — roughly 15 minutes of layout thinking for 42 parts, plus the reading. What
the tools still own, and the agent cannot steer, is the cosmetic layer: the
parity-driven global labels, caption placement, silk text, and one stray
PWR_FLAG. Those are the things a judge will see first.

## Files
`afe4ch.kicad_pro/.kicad_sch/.kicad_pcb` (routed, final), `afe4ch_unrouted.kicad_pcb`,
`afe4ch_routed.kicad_pcb(.route.json)`, `afe4ch.spec.json`, `afe4ch.constraints.json`,
`make_spec.py`, `build.py`, `build{1,2,3}.log`, `build_result.json` (build 3),
`erc.json`, `drc.json`, `drc_unrouted.json`, `renders/r1 r2 r3 final/`.
