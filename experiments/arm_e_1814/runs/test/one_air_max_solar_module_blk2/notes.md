# Arm E: one_air_max_solar_module_blk2 (TPS62903 buck, 24 parts)

## Final result
- **Parity: exact.** matched 12/12, extra 0.
- **ERC:** `pin_not_driven` x3 only (C27.1 on PGND, R72.2 on VIN, C43.2 on +5VBAT). The rails are driven from another sheet, so this is the expected class. The no-draw baseline has the same 3.
- Build time is about 4-5 s per pass and it is deterministic: the final `build/` is byte-identical to iteration v10.
- The spec differs from the sealed fixture only by the added top-level `draw` list. No per-part fields were changed.

## How the layout is expressed
`draw` holds 20 entries: 11 `place` and 9 chains. Every part's position comes from one of these entries.

- **Skeleton.** R72 is placed on the sheet's left edge. U6 is placed relative to R72, **rotated 180** and row-aligned (`pin:R72.2=U6.6`). The rotation puts VIN, MODE, SS and FB/VSET on the left, with VIN on the top row, and puts SW, VOS and PG on the right.
- **Input (left to right).** SYS decoupling C26 and C27 sit on the left. R72 (0 Ω) leads to the VIN rail. R73 (0 Ω) hangs up to VBAT, and TP8 sits above it. The input caps C48, C46 and C47 hang down, and the rail runs into U6.VIN.
  - The chain is anchored on **R72.2**, not on U6. It ends in a branch with **two `to`s into U6**: one straight into VIN, and one into EN via `hv`, `jog -10.16`, running over the top of the chip.
  - This is the only way to get the 7-member VIN/EN net fully wired, and so claimed. See the problems section.
  - TP7 sits above R72.1, wired by a `to`.
- **Strap pins.** R42 (MODE) and C49 (SS) hang down to PGND in a staircase: the upper pin's part sits further left, so no part body crosses a lower pin's wire.
- **Output (right).** L2 is placed right of U6, rotated 180 and aligned so that `SW=L2.2`. A chain anchored on L2.1 branches three ways:
  - down to the output caps C43, C42, C45 and C44;
  - `to U6.3`, the VOS sense line over L2;
  - `to R39.2`, the top of the divider.
- **Feedback divider.** R39 is placed under L2, and a chain anchored on R39.1 runs left along a row under the chip. R40 hangs to PGND. The chain branches into a `to U6.9` (straight up to FB/VSET) and a `to TP2.1` (straight down).
- **PG.** TP1 is placed directly under the PG pin, joined by a single `to`.
- **Bootstrap block** (C28, L1, C29 belong to another converter's inductor). L1 is placed above U6. C28 and C29 are placed vertically above L1's two pins, rotated 270, joined by `to`s. BTST1 and BTST2 end on router labels.
- **Rendering of rails.** Every signal net except PGND ships as a drawn wire (`template`/`wire`). PGND ships as per-pin labels, because the tool has no glyph for `PGND` or `+5VBAT` (`power_symbol_for` only knows GND, +5V, +3V3 and similar), so ground is text labels, not symbols.

## Where the tools did not do what the spec said
1. **A `to` into the anchor's own part declines.** A `to U6.5` from a chain anchored on U6.6 declined with "crosses foreign pin tip U6.6": the target part's other pins, including the anchor pin, become foreign. The same happened for `to U6.3` from a chain on U6.2.
   - Workaround: anchor on the other end (R72.2, L2.1). Two `to`s into U6 from one chain's branch, and `to`s into U6 from three different chains, all worked. The "one `to` per target part" warning did not bite here.
2. **A net with two pins on one IC cannot be claimed by a chain anchored on that IC.** When a net is left unclaimed, the router's fanout rule (more than 3 members means labels) turns the whole net into per-pin labels. The pose's wires are then dropped: v1 and v2 showed 7 overlapping `Net-(U6-EN)` labels.
3. **A `label` step on a single-member net (BTST1, BTST2) was dropped, leaving the pin unconnected** (2 `pin_not_connected` errors). `shunt_up` also "covers" a single-member far net and gives the same result.
   - Fix: place the part with `place` and join it with a `to`, so the far net stays the router's and gets its label.
4. **Labels on left-facing pins can run inward over the symbol.** This hit the VSET label at U6.9 in v3 and BTST1 on a horizontal C28 in v4-v7. It was avoided by making those nets drawn, or by turning the part vertical.
5. **Fully drawn nets carry no name anywhere.** SYS, VBAT, VIN and +5VBAT are all drawn as wire, so the sheet never says which rail is which. Only the TP values (all `T_PG` from the source) and the part values hint at it.
   - This is the biggest legibility cost of "draw everything", and the grammar has no way to add a name label to a claimed net.
6. **The subsystem frame is the bbox of subsystem members only**, and TPs, U6 and C49 carry no subsystem. A test point at the far left edge (v4, v5) fell outside the drawn box. It was fixed by moving TP7 above R72.
7. **I could not control caption sides.** The staircase and the input caps had overlapping captions until I widened the spacing. The cost is that the 0.1 µF VIN decoupler C47 sits about 43 mm from the VIN pin instead of next to it.
   - This is forced by the pin order: VIN is on the top-left row and the strap parts must hang down past it.
8. **No part was moved by clean-up.** Every posed part stayed put, and I needed no `role: filter`.
9. The L2 value text is placed by the serializer about 8 mm above-right of L2, well away from the part. `captions` only applies to chain-placed parts.

## Iterations
11 builds through `check.py`: baseline plus v1-v10. Separately, I ran about 8 diagnostic `_run_once` passes to read the `user_pose` decline and claim reasons, which `check.py`'s `layer2` output does not show. Wall time was about 60 minutes.

## Honest assessment
The final sheet reads like an engineer's drawing of a buck converter:
- input on the left, with SYS decoupling, the two 0 Ω source-select jumpers and the input caps;
- the IC in the middle with EN strapped to VIN over the top;
- SW to L2 to the output caps on the right, with VOS sense;
- the feedback divider directly under the chip;
- straps hanging to ground and test points on their nets.

It has no crossings, no wires through bodies and no label pile-ups, and 13 of 14 nets are drawn wires. That is a large improvement over the auto-placed baseline, which was a scatter of labelled parts with long diagonal-ish runs.

The weaknesses:
- Rails are unnamed on the sheet: no SYS, VBAT or +5VBAT text, and ground is 13 `PGND` text labels, not symbols.
- The VIN 0.1 µF sits far from its pin.
- The unrelated bootstrap block just floats above the chip.

Getting there needed real knowledge of the tool internals: the per-pose claim rule, anchoring on the far end to reach two pins of U6, and `place`+`to` versus `shunt` for single-pin nets. The docs alone would not have been enough; reading the decline rationale through the diagnostics was essential.
