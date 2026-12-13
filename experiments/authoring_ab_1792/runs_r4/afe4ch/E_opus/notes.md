# afe4ch — arm E (agent layout, MCP mechanics), model claude-opus-5-5

## Final numbers (files in this directory)

| check | result |
|---|---|
| ERC (`kicad-cli sch erc --severity-all`, `erc.json`) | **0 violations** (0 errors, 0 warnings); `core.verify` `erc_completeness.clean = true`, 0 net merges |
| DRC (`kicad-cli pcb drc --schematic-parity --refill-zones --severity-all`, `drc.json`) | **0 errors**, 1 warning (`silk_overlap`: U2's reference text touches U2's own silk outline) |
| unconnected | **0** (88 before routing) |
| schematic parity | **0** |
| netlist partition (build_project) | 27/27 spec nets, 0 merged, 0 split |
| draw entries honoured | **36 / 36** posed, drift `{}`, anomalies `[]` (one entry reported ORDER-BOUND: posed on the automatic second try) |
| board | 75.5 x 27.5 mm, 2 layers, GND pour on B.Cu, 229 track segments (F.Cu 512 mm, B.Cu 64 mm), 30 vias |
| footprints at my constrained pose | 42 / 42 (checked x, y, rotation against `afe4ch.constraints.json` on the routed board) |
| routing | `autoroute` via `route_serial.py … best` -> engine `freerouting`, 29.8 s, `drc_clean: true` |

Build call: `build_project(spec, ".", "afe4ch", preserve_edits=False, auto_split=False, place_board=True,
generate_pours=True, pour_thermal=False)`. `lever_selection.ran = false` (size gate), no lever pinned, no
`lever_budget_seconds`, no `place_board` search modes, no `refine_region`. No `.kicad_sch` / `.kicad_pcb` text was
hand-edited. The routed board was produced from `b2/afe4ch.kicad_pcb`, which is byte-identical to the unrouted
board the final in-place build emitted (`cmp` checked, also `.kicad_sch` and `.kicad_pro`), then copied over it;
the unrouted copy is `unrouted/afe4ch_unrouted.kicad_pcb`.

Regenerate everything: `gen_spec.py` (spec incl. `draw`) + `gen_board.py` (constraints) -> `full.sh .` -> route.

## How the layout was expressed

**Schematic — 36 `draw` entries, every one of the 42 parts covered (19 `place`, 17 chains):**

* One part is the root: `J1` `relative_to: sheet, side: left, mirror: y`. Everything else hangs off it by
  `place` entries: `U1#u2` right of J1 with `align pin:J1.2=U1.5`; `U1#u1` above it, `U1#u3`/`U1#u4` below
  (ink-box gap 25.4 -> 35.56 mm channel pitch); `U2` right of `U1#u2` (`align pin:U1.7=U2.5`); `J2` right of U2
  (`mirror: x` so ALERT/SCL/SDA come out in U2's pin order, `align pin:U2.10=J2.4`); the four BAT54S clamps
  `above` their op-amp unit with `align pin:U1.<+in>=Dn.3` (COM lands straight above the + input pin);
  the four feedback resistors `below` their unit, `rotation: 270`; `U3` above J2; `U1#u5` below U2, `C9`/`C10`
  beside it.
* Per channel three chains: + input (`branch`: [`gap`, `shunt_down` Cin, `series` Rin, `gap`, `to J1.n` `vh`]
  and [`to Dn.3`]); − input (`gap`, `branch`: [`gap`, `shunt_down` Rg] and [`to Rf.2` `vh`]); output (`gap`,
  `branch`: [`series` Rout, `gap`, `shunt_down` Cout, `gap`, `to U2.n` `vh`] and [`to Rf.1` `vh`]).
  The knee gaps before each `to` are staggered by hand so the four input runs and the four ADC runs fan
  into J1 / U2 as non-crossing staircases.
* I2C/ALERT: three chains off U2 with `shunt_up` pull-ups at different `drop_mm` so the three resistors sit
  on one row, ending `to J2.n`. LDO: `shunt_down C12`, `series R17`, `series D1` off `U3.2`; `C11` hangs off
  `J2.1`.
* `captions: true` on all chains, `override: true` on every entry.
* One `subsystem` string on every part, used only to give the tool's sheet frame a meaningful title
  (the default was `subsystem_0`). `U1` expanded to five per-unit entries as the brief allows.
  Parts, values, symbols, footprints and nets are otherwise identical to the given spec (checked by script).

**Board — `afe4ch.constraints.json`, 42 `fixed` entries with `lock: true`, plus `board.size_mm` / `origin_mm`.**
Signal flow left to right: J1 on the left edge, U1 with channels A/B fanned out on its left and D/C mirrored
on its right (feedback pair on an outer row, Rin -> clamp -> Cin on an inner row ending at the + pin, C9 on
the V+ pin row), then a 4-row anti-alias R/C grid, U2 rotated so AIN pins face the grid and I2C pins face J2,
pull-ups between U2 and J2, the LDO under J2 with VI next to the +5V pin and the tab/output towards U2.
I wrote two offline helpers: `pads.py` (reads pad world positions + nets back from the emitted board — every
rotation I predicted was confirmed) and `textcheck.py` (courtyard / reference-text / value-text box overlaps
for a candidate layout, so I could iterate without building).

Two board iterations, both routed 0-unconnected / 0-error on the first attempt:

* v1 (`gen_board_v1.py`, 59 x 28 mm, `r1/`): compact, electrically tight, but 47 `silk_overlap` warnings —
  reference and value texts collided everywhere.
* v2 (final, 75.5 x 27.5 mm): parts on ~4 mm rows, passives horizontal, spacing chosen with `textcheck.py`
  so the texts land in free space: 1 `silk_overlap`. About 26 % more board area — a deliberate trade of
  area for legibility. v1 is the better board if area matters more than a readable silkscreen.

## Where the tools did NOT do what my layout said (or I could not say it)

Schematic:

1. **`place` has no offsets and no absolute coordinates.** Cross-axis position is "centred" or one pin pair
   on one row/column, nothing else. The whole sheet had to be built as a tree of relative placements, and
   things like "this block 20 mm lower" can only be approximated by choosing which pin pair to align.
   `relative_to: sheet` means "beyond everything on that side", not a position. Vertical position of the
   drawing on the page is the tool's (the frame ends up overlapping the title-block corner in the page view;
   my one attempt to shift it made channel 1 worse and was reverted, see `t1/`).
2. **Chains cannot draw a vertical series part or run back against the frame axis**, so the feedback
   resistor under the op-amp had to be a `place` + two `to` wires instead of a chain element, and R17 -> D1
   had to lie flat.
3. **`override` is needed on `place` too, and a part with no `place` entry keeps its recognizer.** In my
   first tree `U1#u1` was the root (no entry), so `opamp_noninverting` kept owning it and dropped a
   `PWR_FLAG` on signal net AIN1_F that pushed the net label onto the clamp diode. Re-rooting on J1 fixed it.
4. **Power nets are never drawn as wires.** +3V3 after the LDO is a glyph per pin (C12 and R17 sit next to
   each other but are not joined). Power-glyph placement is entirely the tool's: at J2 the +5V and GND
   glyphs overlapped each other (`inter_net_power_symbol_overlap`); stub wires off the pins did not move
   them. The workaround was to move C11 onto the J2.1 run, which made the tool put the +5V glyph on C11.
   So C11 is drawn at the connector, not at the regulator input where I wanted it.
5. **Channel 4 differs from channels 1–3 although its entries are identical**: C7's and R15's GND were
   joined by a wire with one sideways GND glyph, and C7's value text landed under R13 next to R13's value.
   I did not find the cause (it is not the page bottom) and could not influence it.
6. **Net labels are the tool's.** `single_sheet_global_labels="one"` adds one global label per net (needed
   for parity), where it likes: three stacked on J1's pins, one on the J1.4 run, vertical ones on the wires.
7. **Captions.** `captions: true` fixed most text collisions for chain parts, but captions of `place`d parts
   are not controllable; at a 33 mm channel pitch the feedback resistors' value text moved onto the
   resistor, which is why the pitch stayed at 35.56 mm.
8. Three wire crossings remain (SCL and SDA pull-up risers cross the ALERT / SCL lines). That is my drawing
   choice, accepted by the tool, and reported by it as `lethal_visual_short.crossing = 3`.
9. Declines seen while iterating (all loud, all fixed from the rationale): `place` without `override`
   (11 entries), a chain wire through a body the generic placer had put in the way after another chain
   declined, a chain wire through `U1#u5` where I had put the supply unit on channel 1's output row.
10. Per-part `subsystem` groups produced overlapping frames with their title bars on top of other blocks
    (`s6/`); I fell back to one frame.

Board:

11. **Every locked pose was honoured exactly** — nothing moved, no declines. This side did what it was told.
12. **Reference/value text positions cannot be set** (library default offset, text kept horizontal). This
    is what forced the v2 re-layout: the only way to get a readable silkscreen was to move the parts.
    Vertical passives always collide with their own text, so v2 uses horizontal ones almost everywhere,
    which costs a slightly longer feedback loop than v1's resistor placed directly across pins 1–2.
13. `generate_pours` gave a GND pour on B.Cu only; no F.Cu pour and no stitching (not requested).
14. The tool warns `pin/pad mismatch on U3` (3 symbol pins, 4 pads incl. tab) — given by the spec, harmless.

## Time

Start 16:30, finished 17:13 local: roughly 43 minutes wall-clock, well under the 2–3 h budget.
About 20 `build_project` runs (35–70 s each), two routing runs (30 s each plus queueing behind another
arm's Freerouting lock).

## Honest assessment

It worked well, and faster than I expected. The baseline (no `draw`, `probe0/`) scatters the four channels
around the sheet and stacks all the output RCs beside the ADC; with the layout decided by me the sheet reads
left to right as four identical rows, every signal net is a drawn wire, and ERC / parity / netlist were
clean on every single build — I never had to think about connectivity, net names, power flags or junctions.
On the board, locked poses plus Freerouting gave a clean route on the first try for both layouts.

What it cost: the schematic grammar is relative-only and I needed ~12 builds to learn its behaviour
(override on `place`, recognizer residue, where glyphs and captions land). The remaining blemishes in the
final sheet are all things the grammar does not let me decide: glyph placement, label placement, the
channel-4 ground, the frame against the title block. On the board the limit is text: I can place parts but
not their designators, so legibility had to be bought with area.

Not verified: I judged the results by ERC/DRC and by eye on the renders only. I did not run
`score_schematic` or `draw_ab`, did not run `validate_against_fab`, and did not check the layout
electrically (loop areas, the 45 mm AIN3/AIN4 raw-input runs to the right side of U1, the +3V3 trace that
passes under U1). The routed board has only been through one Freerouting run; I did not try alternatives.

## Renders I looked at

`sch.png` (final, cropped), `sch_page.png` (final, full page), `pcb.png`, `pcb_F_Cu.png`, `pcb_B_Cu.png`
(final routed), `pcb_unrouted.png`. Iteration history: `probe0/` (unmodified spec), `s1`…`s12` (schematic
iterations; `s6` subsystem frames, `s10`/`s11` tighter pitch, `s9` = `s12` = final schematic), `t1/`
(reverted page-shift experiment), `s7`…`s12` + `r1/` (board v1 unrouted / routed), `b2/` + `r2/` (board v2).
