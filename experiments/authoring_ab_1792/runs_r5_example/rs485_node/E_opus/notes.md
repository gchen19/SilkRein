# Arm E — "agent layout, MCP mechanics" — rs485_node (45 parts, 30 nets, 2-layer)

Model: claude-opus-5-5 (the caller is the arm; no sub-agent). Issue SR-2004. Code under test: `origin/main` @ ab7832d0.
Checkout: `~/SilkRoute`. Prompt as filled: `prompt_filled.md`.
Results and the defect list for the whole example (E vs the no-`draw` baselines): `../RESULTS.md`.

## Final numbers (measured)

- ERC (`kicad-cli sch erc --severity-all`, `erc.json`): **0 errors**, 1 warning (`lib_symbol_mismatch` on U2 MAX485E —
  the baseline has it too, so it is the emitter's, not the layout's).
- DRC (`kicad-cli pcb drc --schematic-parity --refill-zones --severity-all`, `drc.json`): **0 errors**, 20 warnings
  (all `silk_overlap`); **unconnected 0**; **schematic parity 0**.
- Autoroute (`route.sh` -> `harness/route_serial.py … best`): ok, Freerouting, drc_clean, unconnected_after 0, 19.1 s,
  waited 0 s for the lock. One attempt.
- `build_project`: `netlist_partition` ok (30 nets, merged [], split [], renamed [], `names_checked` true, 141 pins
  compared); `lethal_wire_on_pin` 0, `lethal_visual_short` 0, `lethal_wire_on_body` 0; build 32.6 s.
- `draw`: 39 entries (16 `place`, 23 chains) — 39 posed, 0 declined, 0 drifted, 0 anomalies; all 45 parts are posed by
  an entry (16 placed, 29 by chains). 19 recognizer emissions retracted + 5 partially (all by `override: true`).
- Board: 45/45 locked anchors, `placement.legal` true, score (0,0,0,0), HPWL 269.8 mm, `outline_fit.ok`; every
  footprint in the routed file is at its constraint (checked against the file: 0 mismatches). 70 x 46 mm, 241
  segments, 35 vias, 663.6 mm of track, one GND pour (B.Cu).
- `harness/evaluate.py` (`eval_summary.json`): netlist exact, lex (no spec) **(0, 2, 44, 37)**.
- Lenses (`score_lenses.json`): production (0,2,44,37) / eyeball (0,4,11,39) without the spec; with the spec
  (0,11,47,37) / (0,13,14,39) — the extra 9 HARD are `critical_attach_far`, of which 2 are real (my crystal block is
  48–56 mm from U1) and 7 are a role misreading (the ferrite bead L1 scored as an "oscillator", the +5 V decaps as its
  "load caps"; the baseline gets the same 7).

## How the layout was expressed

### Schematic — one A4 sheet, five titled blocks, `auto_split=False`
`make_spec.py` writes the `draw` list. Skeleton = a tree of `place` entries rooted at U1 (sheet left):

- **MCU**: U1; C3 above-left (`align pin:U1.20=C3.1`), C4 left of the lower pins; L1 (rot 270) above, pin 2 facing the
  AVCC column, chain `L1.2: gap, shunt_down C5, to U1.18` (the only `to` onto a vertical pin); `U1.20: gap,
  shunt_down C6`; status LED `U1.13: series R9, series D5`. Every other MCU pin is left to the per-pin label pass.
- **Clock, reset, ISP** (column right of the MCU): Y1 `align pin:U1.8=Y1.1`, chains off both crystal pins
  (`gap, branch[[gap, label],[shunt_down C]]`); SW1 `align pin:U1.31=SW1.1` with
  `gap, branch[[gap, label],[shunt_up R1],[shunt_down C12]]`; J2 below SW1.
- **Power** (top right, on L1's row): U3 right of L1, U4 right of U3 (`align pin:U3.2=U4.3`), D4 right of U4;
  `U3.3: gap, shunt_down C8, series D1`; `U3.2: gap, shunt_down C9, gap, shunt_down C10, gap, label` (a drawn +5 V
  run ending on the rail symbol); `U4.2: gap, shunt_down C11, label`; `D4.2: series R8`.
- **RS-485**: U2 below U3 (`align pin:U3.3=U2.1`), C7 above it, J1 right of it, R10 below J1 with `R10.2: series D6`;
  `U2.1` pull-up + label, `U2.3: gap, branch[[gap, shunt_down R11, label],[to U2.2]]`, `U2.6: gap, shunt_up R6, gap,
  shunt_down R5, gap, label`, `U2.7: gap, shunt_down R7, gap, label`, and a two-row TVS staircase off J1.3/J1.4.
- **Sensor + analog headers** (bottom): J3 below U1 with `mirror: y` (pins face right), J4 right of it facing left;
  staggered pull-ups off J3.2/3/4 and staggered RC filters off J4.2/3 so no shunt crosses a neighbouring 2.54 mm row.

Deviations from the brief, the same ones the round-4 Opus arms made: a `subsystem` string per part (it titles the
frames) and `sch_gd_levers={"label_outward_justify": True}`. Parts, symbols, footprints, values and nets are unchanged.

### Board — 70 x 46 mm, `place_board=True`, every ref `lock: true` (`make_constraints.py`)
Terminal block J1 on the left edge with the TVS / termination / bias column and U2 (rot 180: A/B toward J1, logic
toward the MCU) beside it; power strip along the top in signal order (J1.1 → D1 → C8 → U3 → C9 → C10 → U4 → C11 →
power LED); U1 (TQFP-32, rot 0) centre with the VCC decaps on pins 3–6, AREF/AVCC parts on pins 18–21, crystal at
pins 7/8, status LED under PB1, reset switch above; sensor header J3 and analog header J4 on the right edge with
their pull-ups / RC filters on the pin rows; ISP header on the bottom edge. `make_constraints.py` checks rotated
courtyards and the outline before the build.

## Iterations (9 builds, 33–125 s each; `scratch/v*/`)
v1 first full pose: 38/38 posed; sheet ran into the title block; +3V3 glyph on R2. v2/v2s: row 3 moved under the MCU
(J3 mirrored), lever + `subsystem` tags: titled frames, but the headers frame swallowed the MCU. v3: power LED laid
on the power row, gaps. v4: frames sane but page escalated to A3. v5/v6: back to A4, frames separated. v7: tried to
end the +5 V run on U4.3's tip — declined. v8 = shipped (rebuilt byte-identical in the run dir).

## Where the tools did NOT do what the layout said
Numbered as in `../RESULTS.md` (repros there).

1. **A frame is lifted over a foreign block** (D2). With the header row under U1, the "Sensor + analog headers" frame
   was drawn 100 mm taller than its parts, across the MCU and clock blocks (v2s, v3). I worked around it by parking
   C4 beside U1's lower-left corner; that is the only reason C4 is not next to C3.
2. **A `to` onto a rail pin draws nothing** (D8). `…, shunt_down C10, to U4.3` on +5V is recorded `posed`, yet no
   wire of the run is on the sheet (each part gets its own glyph). Ending the same run on `label` keeps it.
3. **A `gap` that ends exactly on a same-net pin tip is declined** as "crosses foreign pin tip U4.3" (D5); the run
   has to stop short, so U4.3 carries a second +5V symbol 10 mm from the first.
4. **Things I could not place** (all the tool's finish): the per-net global labels `one_global_label` adds on nets I
   had fully wired (AIN1's flag lies across the AIN2 and GND wires at J4; AVCC's over L1's value; STAT / STAT_LED /
   TX_LED / PWR_LED flags); U4's value text on its own +5V glyph; the GND glyph of J3.5 drawn into the mirrored
   connector; the PWR_FLAG positions; both stacked VCC pins' glyphs.
5. **Grammar limits I hit**: chains cannot anchor on U1's top/bottom pins, so the VCC decaps are placed, not wired;
   `place` has no offset, so "left of the VCC pins" had to be said as `align` to an unrelated pin; adjacent 2.54 mm
   rows force staircases; R5 (across A/B, rows 5.08 mm apart, part 7.62 mm long) could not be wired at both ends by
   one chain per net, so its B end is a label.
6. Nothing was moved after posing: 0 drift, 45/45 anchors honoured.

## Time
Start 15:24, shipped build 15:57, route 15:58, evaluation + probes + baselines until about 16:20 (PDT). The layout
itself took about 35 min, of which roughly half went on the frame defect and the A4/A3 page budget.

## Honest assessment
The mechanics held: every pose landed where I put it, the netlist is exact, parity is 0, the board is fab-clean on
the first route, and each of the three declines / surprises I hit was reported in `result["draw"]` or a lethal scan
rather than found by accident. Against the same spec without `draw` the difference is large (lethal 12 → 0).

It is still not a sheet a careful person would sign off:
- **My own choices.** The crystal is a labelled block 50 mm from the XTAL pins (the grammar could have wired it with
  two jogged `to`s; I did not spend the builds). U1 is a label farm — only 3 of its 23 connected pins have a drawn
  wire. C4 is parked at the lower-left corner for a frame workaround. R5's B end and the whole J1 side are labels.
  The second +5V symbol in front of U4. The board is 70 x 46 mm with a wide empty band right of the MCU; +5V crosses
  the board as two long diagonals; the silkscreen (reference + value on every part) is unreadable in places.
- **The tool's finish.** Label flags across foreign wires at J4, a GND glyph inside J3, value text on a power glyph,
  vertical flags on short internal nets.
