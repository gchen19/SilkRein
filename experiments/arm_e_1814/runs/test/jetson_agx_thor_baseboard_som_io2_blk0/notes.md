# Arm E notes — jetson_agx_thor_baseboard_som_io2_blk0 (14 parts)

## Final result

- Netlist parity: **12/12 matched, 0 extra, 0 missing** (`check.py` `parity: true`).
- ERC: **0 errors**. `kicad-cli sch erc --severity-all` reports only the two
  cosmetic warning kinds every sheet in this corpus carries
  (`footprint_link_issues` x14, `lib_symbol_issues` x14 — no footprint library
  table / imported symbols); no `pin_not_driven` at all, since every net on
  this sheet has its driver here (the oscillator outputs) or a power glyph.
- `layer2`: 14 `user_pose` entries engaged, 0 declined, `fell_back_to_generic: []`.
  One recognizer fired (`decoupler`) but every part position is from the spec.
- Build time ~4-8 s per build (one deterministic pass); no hangs.
- Final spec: `jetson_agx_thor_baseboard_som_io2_blk0.spec.json` (also kept as
  `draw_final.json`, injected by `set_draw.py`). Earlier layouts are
  `draw_v1.json` … `draw_v7c.json`; their renders are `build/v1.png` … `v6.png`
  and `build/v7_compare.png`.

## The circuit and the intended drawing

Two identical reference-clock blocks: an oscillator (Y1 100 MHz, Y5 156.25 MHz)
with a 100 nF decoupler, a 100 k pull-up on EN, 33 R series resistors on the
differential outputs, and 49.9 R terminations to GND on the far side of the
series resistors. The sheet was cut from a larger design, so `C2_REFCLK±` and
`SFI_REFCLK±` leave the sheet by name.

Intended reading, per block, left to right:

```
            +3V3            +3V3 (rail into VCC and the pull-up)
             |               |
            C11      +3V3 --[R11 100k]-- EN   Y1   OUT+ --[R8 33R]--- C2_REFCLK+      C2_REFCLK+ --[R193]-- GND
             |                          GND        OUT- --[R190 33R]-- C2_REFCLK-      C2_REFCLK- --[R191]-- GND
            GND                          |
                                        GND
```

Y5's block is the same drawing 30 mm below, oscillators in one column.

## How the layout was expressed (14 `draw` entries)

| what | entry |
|---|---|
| oscillators | `place Y1 relative_to sheet side left`; `place Y5 relative_to Y1 side below gap 30.48 align pin:Y1.6=Y5.6` (same column) |
| EN pull-ups | chain on `Y1.1` / `Y5.1`: `gap 8.89`, `series R11` / `R1` (far pad +3V3 comes from the power pass) |
| decouplers | `place C11 relative_to Y1 side left gap 38.1 rotation 90` (pin 2 = +3V3 on top, pin 1 = GND below); same for C199 vs Y5; both get `"role": "filter"` |
| series 33 R | chain on `Y1.4` / `Y1.5` / `Y5.4` / `Y5.5`: `gap 6.35`, `series R8|R190|R2|R3`, `label` |
| terminations | `place R193 relative_to Y1 side right gap 38.1 rotation 90`, `place R191 relative_to R193 side right gap 17.78 rotation 90`; same for R5 / R4 vs Y5 |

The terminations are deliberately NOT in the output chains: a `label` step is
dropped on a net the pose wires completely, so chaining `series R8 → shunt R193`
would have left `C2_REFCLK+` nameless. Placing the termination separately and
ending the chain with `label` keeps the off-sheet net named at both ends
(the router draws the termination's top pad by the same name, GND glyph below).

## Where the tools did not do what the spec said

1. **`place … relative_to <chain-posed part>` is unreliable.** v1 placed R193
   "below R190" and R5 "below R3": R190/R3 are moved by their series chains in
   Layer-2, but the `place` is asserted before Layer-2 from the part's
   *solve* position, so R193 landed 25 mm right of R190 and R5 ~180 mm away.
   Fix: anchor every `place` on a part that is itself `place`d (Y1/Y5/R193/R5).
2. **Decoupler clean-up overrode `place`.** v1 put C11 and C199 next to their
   oscillators; the decoupler pass stacked both above Y1. `"role": "filter"`
   on both caps stopped that (v2 onward).
3. **`shunt_up` on the pad-1-origin resistor landed one grid off** (v4): the
   near pad sat on the GND row instead of the EN row. `drop_mm: 5.08` fixed
   the geometry (v5), but a vertical pull-up next to the VCC pin made the
   power pass rotate Y1's GND glyph sideways and park the GND PWR_FLAG on the
   EN row (v5, v7a). The horizontal series pull-up (v3/v7c) is what the power
   pass draws cleanly, so the final keeps that even though a vertical pull-up
   is the more canonical drawing.
4. **Chaining the decoupler off the GND pin declined silently** (v6):
   `anchor Y1.3 → gap → shunt_up C11` produced no wire; C11 was placed free
   and the VCC glyph of Y1 got rotated with a flag on it. No decline reason
   appears in `layer2` (it lists engaged poses only), so this was diagnosed
   from the render. Dropped.
5. **Glyph / caption placement is the power pass's, not mine.** Where the
   `+3V3` glyph on R11's far pad points (left), where the single GND
   `PWR_FLAG` goes (always Y1.3's glyph, drawn up into the EN/GND gap), and
   that the router draws Y1.6's VCC as a wire over to R11's glyph instead of a
   second glyph — none of this is expressible in `draw`. The final render
   happens to be clean; the gaps (38.1 mm for the caps and terminations) are
   larger than I would draw by hand purely to keep those auto-placed texts off
   each other (v3's "C11+3V3" and v7c's "SFI_REFCLK+SFI_REFCLK+" collisions).
6. **The router shifted a posed label**: the `label` at R2's far pad sits
   2.54 mm further right than R8's (161.29 vs 158.75) — harmless after the
   gap increase.
7. `place … relative_to sheet side left` for Y1 engaged, but with every other
   part hanging off Y1/Y5 the "sheet" relation is effectively just "somewhere".

## Build iterations

13 builds: 1 baseline (no `draw`, to see the default — decouplers posed by the
recognizer, everything else fell back to the generic placer), then v1–v6, a
v3 re-build for comparison, three variants 7a/7b/7c built side by side, and
two final builds (7c, then 7c with the termination gap widened to 38.1 mm).
Every build had exact parity and zero ERC errors; all iteration was on the
render.

## Honest assessment

The result is a sheet I would accept in review: two identical, recognisable
oscillator blocks, signal flow left to right, +3V3 up and GND down, series
resistors on the output rows, terminations named and grounded, no overlapping
text and no misleading junctions. The mechanics worked well for what the
grammar covers — chains and `place` engaged 14/14 and parity never broke. The
cost was in what the grammar does not cover: glyph direction, the PWR_FLAG,
caption placement and the post-pose clean-ups are decided by later passes,
and three of the six versions I threw away were rejected for those, not for
the layout I asked for. The two compromises I would not make by hand are the
horizontal EN pull-ups (a vertical pull-up triggered the glyph rotation) and
the decouplers sitting ~38 mm left of the chips rather than beside the VCC
pin, both chosen so the auto-placed `+3V3` texts stay clear. About 45 minutes
of work.
