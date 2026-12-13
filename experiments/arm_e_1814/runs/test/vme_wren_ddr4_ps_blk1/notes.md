# Arm E: vme_wren_ddr4_ps_blk1

## Final result
- **Parity:** exact, 3/3 partitions matched, 0 extra (GND, P1V2, P2V5).
- **ERC:** 0 errors. The only warnings are `footprint_link_issues` ×24 and `lib_symbol_issues` ×24. Both come from the Altium-imported library names and have nothing to do with the layout.
- **Layer 2:** all 24 `place` entries engaged (`user_pose`). None were declined, and no `decoupler` recognizer emission survived.
- **Build time:** about 4–12 s per build.

## The circuit
This sheet is a pure decoupling bank with 24 ceramic capacitors and no ICs:
- **P2V5:** 4 caps (C150 and C155 at 4.7 µF; C153 and C156 at 100 nF).
- **P1V2:** 20 caps, which split into two identical groups of 10: 2 × 4.7 µF, 4 × 470 nF and 4 × 68 nF. They are C174–C185 and C194–C205, probably one group per DDR4 device.

Pin 1 goes to GND on every cap and pin 2 goes to the rail. The symbol is natively horizontal, and its origin is on pad 1.

## How I expressed the layout
I used only `place` entries, one per part (24 in total), each with `"rotation": 90` and `"override": true`. Rotation 90 puts pin 2 (the rail) on top and pin 1 (GND) at the bottom. The entries build a grid of three visually separate blocks:

| row | parts | block |
|---|---|---|
| 0 | C150 C155 C153 C156 | P2V5 bank: bulk caps first, then 100 nF |
| 1 | C174 C175 C178 C179 C182 | P1V2 group A |
| 2 | C183 C180 C181 C184 C185 | P1V2 group A |
| 3 | C194 C195 C198 C199 C202 | P1V2 group B |
| 4 | C203 C200 C201 C204 C205 | P1V2 group B |

- **Anchors:** C150 is placed at the left of the sheet. Each row's first cap is placed `below` the previous row's first cap, with a gap of 12.7 mm inside a group and 22.86 mm between blocks. Each other cap is placed to the `right` of its left neighbour with a 27.94 mm gap, which makes the column pitch about 33 mm so the 25–28-character values fit.
- **The 100 nF values:** the 100 nF parts carry a 46-character value, so C153 → C156 uses a 60.96 mm gap. That puts C156 exactly in the fourth column and keeps the grid aligned.
- **Rails and ground:** the tools supply these. Each cap gets a `P1V2`/`P2V5` net label on its top pin and a GND glyph on its bottom pin, and C150 also gets a PWR_FLAG.

The spec generator is `exp/gen.py`. The final spec was made with `gen.py … 27.94 12.7 60.96 22.86`.

## Where the tools did not do what I wanted
1. **Chains cannot draw a rail across a bank of vertical caps.**
   - An anchor must be a pin that points horizontally, so the only way to get a chain is to leave one cap horizontal as the anchor.
   - I tried that in iteration B: a chain anchored on `C150.2` / `C174.2` with `gap_mm` + `shunt_down` for every other cap.
   - The chains engaged, but the caps with their origin on pad 1 hung at staggered heights.
   - The P1V2 rail came out as a net label on every pin rather than a drawn wire, even though that chain wired all 20 members. The sheet was a mess, so I dropped chains.
   - Even if the chain had worked, a fully wired net drops its `label` step, which would leave the rail with no name.
   - The result: the "drawn rail wire with caps hanging to GND" look could not be expressed. Every cap carries its own rail label instead.
2. **Reference and value text placement cannot be controlled for `place` entries.** `captions` applies only to chains.
   - Each reference designator (e.g. "C156") sits right against the cap's lower lead: it touches the lead but does not overlap it.
   - Each value is placed below the GND glyph rather than beside the body, so a value is tied to its cap only by its left alignment with the column.
3. **`mirror: "y"` does not help.** Iteration F tried it to move the reference to the other side, but it made the GND glyph jog sideways. I rejected it.
4. **Uneven spacing in the first attempt.** In iteration A the spacing was uneven at a 7.62 mm gap, because the "ink box" apparently includes some label or glyph extent. That did not matter once the gaps were wide.
5. **Nothing moved that I did not place.** The decoupler clean-up did not re-space anything, so I did not need `role: filter`.

## Build iterations
I ran 8 builds:
- the baseline with no `draw`;
- A: place-only at a tight pitch;
- B: chains, rejected;
- C: wide pitch;
- D: block gaps;
- E: C156 aligned to the grid, which is the final layout;
- F: E with `mirror y`, rejected;
- the final rebuild of E into `build/`, which renders byte-identical to E.

## Honest assessment
Compared with the baseline, the result is a large improvement. The baseline scattered the caps at random orientations, drew a stray GND wire tree through part of the bank, and let value text collide with neighbours. The final sheet is a regular, easy-to-review grid:
- one P2V5 block and two P1V2 blocks, with the value types ordered bulk → mid → small;
- rails at the top and ground at the bottom of every cap;
- no overlapping text;
- no wires except the stubs.

It is still not what a human would draw. A human would run one rail wire per block with the caps dropping to a GND bus, and would put each value next to its cap. The per-cap rail labels are correct and unambiguous, but they are repetitive. The reference text sitting on the lead is a small cosmetic flaw that I had no spec-level way to fix.

On cost, this was cheap: about 25 minutes, 8 builds of 4–60 s each, and a 30-line generator. For a sheet with no signal flow, `place` alone is enough to set the layout completely. The grammar's chain verbs, which assume a horizontal IC pin as the anchor, have nothing to hang off here.
