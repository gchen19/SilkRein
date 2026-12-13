# Arm E — solar_charger_charge_and_usb_pd_blk0

## Final result
- Netlist parity: **28/28 matched, 0 extra**, exact.
- ERC: **0 errors**. The kinds dict is empty, so there are not even the expected cross-sheet `pin_not_driven` errors.
- Build: one deterministic pass through `check.py`, 14 s. It is byte-identical to my exploration build `b6/`.
- Layer-2: every `place` and chain entry engaged. There were **0 declines** in the final spec. Two recognizers fired: the `usb_front_end` nets were retracted by my CC poses, and no decoupler template took a part.

## How the layout was expressed
All from the spec's `draw` list: 21 `place` entries and 23 chains. I also set `"role": "filter"` on the 12 decoupling caps so the decoupler clean-up would leave them alone. The generator is `d6.json`, merged into the spec by `apply_draw.py`.

- **Charger block (top centre).**
  - U3 (BQ25622) is placed at the top of the sheet with `rotation: 180`. This puts the USB-side pins (VBUS/PMID/SW/CE/I2C/INT/STAT) on the left, facing J1, and the SYS/BAT/analog pins on the right.
  - U3 is the root of the relative placements.
- **USB input (left).**
  - J1 is placed left of U3.
  - The CC pull-downs R15/R14 hang off CC1/CC2 as staggered `shunt_down`s.
  - C1 hangs off VBUS near J1.
- **U3 left pins.**
  - The pin rows are only 2.54 mm apart. Every vertical part is therefore on a "staircase": each shunt sits further out than the rows it crosses.
  - STAT: short stub plus label (top row).
  - INT: R5 `shunt_up` at 25.4 mm.
  - CE: R8 `shunt_down` at 30.5 mm.
  - SW: L1 in series, ending on a +VSYS glyph.
  - PMID: C2/C3 `shunt_down` at 5 mm and 15 mm, below the IC.
- **U3 right pins.**
  - BTST: C4 in series, then a label for BQ25622_SW.
  - REGN: C5 at 40.6 mm.
  - ILIM: R1 at 48.3 mm.
  - BAT: C6 at 55.9 mm.
  - QON, PG, TS and TS_BIAS are labels.
  - The +VSYS bulk caps C7–C10 are a `place`d bank, each aligned so its top pin sits on U3's SYS row.
- **Status block (bottom left).** The LEDs are placed below J1 and mirrored so each chain reads left to right: +3V0 → LED → 470 Ω → node → pull-up up to +3V0 → net label. That is D5/R29/R9 for PG and D6/R30/R7 for STAT. R11 (QON pull-up) is placed beside them.
- **Boost block (bottom right).**
  - U2 (TPS61235) sits below U3, with its VIN column aligned to U3's SYS.
  - U8 (NAND) is left of U2, row-aligned so its output drives EN by a straight `to` wire.
  - R28 pull-up comes off U8 in2. R16 pull-up comes off INACT.
  - L2 comes off SW. C13–C15 hang below the VOUT row.
- **TS/thermistor block.** J7 sits above U3, with a chain J7.1 → R3 down → R2 → label.

## Where the tools did not do what the spec said
1. **Labels on a rotated or mirrored symbol point inward (the worst problem, still visible).**
   - On U3's left side (rotation 180, and also with mirror y in an earlier iteration), labels and power glyphs placed at the pin itself are drawn *into* the IC body, over the pin names.
   - Still visible in the final: `BQ25622_SW` over pin 16 and `+VDC` over pin 18.
   - Where a pose leaves a stub and the label lands at the stub end (STAT, SDA, SCL), the label is readable, though vertical.
   - I could not find a spec-level way to move the SW/VBUS labels off the pin.
2. **Rail nets are never drawn as wires.**
   - A chain that "wires" a cap onto +VDC or +VSYS places the cap, but the wire is dropped and each pin gets its own glyph.
   - So VBUS→C1→J1 and SYS→caps→U2.VIN could not be drawn as a power path.
   - +BATT, with only 2 members, *was* claimed and drawn.
3. **A `label` step on a single-member net drops the label** (SCL, SDA). This left pins unconnected, and ERC reported 2 `pin_not_connected` errors in iteration 4. I removed those chains, and the automatic labels came back.
4. **Declined pose.**
   - In iteration 4, C5 (`shunt_down` from REGN) declined because its body covered L1's pin tip.
   - Series steps take more room than their `gap_mm` suggests: a C4 → 12.7 mm → L1 run ended about 53 mm out.
   - The declined C5 fell back to the generic placer, which put it under U8 with a label and an ERC error.
5. **The PMID chain was swallowed by the decoupler template.**
   - In iteration 1, without `role: filter`, the chain engaged but owned nothing, because C2/C3 were taken by the `decoupler` recognizer. `override` did not help.
   - Setting `role: filter` fixed it.
6. **`label` chains on U3's crowded left side (iteration 2)** produced vertical labels at the wire end, overlapping neighbouring shunts.
7. **Captions wander.**
   - The serializer's occupancy search moves some Ref/Value captions away from their part: `R15` sits by C1, and `L1`/`1uH` are split around the SW row.
   - I did not use `captions: true`.
8. **TS network.**
   - Only one `to` is allowed into U3, and a chain cannot `to` its own anchor part. So TS/TS_BIAS could not be wired to the IC and are label-connected.
   - The router also added extra `Net-(J7-Pin_1)` labels at J7 and R3, which crowd J7's pin 1.
   - J7 pin 2's GND is drawn as a wire loop to R3's ground.
9. **Auto net names.** Labels such as `Net-(U3-TS_BIAS)` and `Net-(J7-Pin_1)` are long and ugly. The spec's net names were left untouched.

Not reproduced here: no build hung (the slowest took 105 s), and no posed part moved after placement.

## Iterations
- 7 builds: b0 baseline (no draw), then b1–b6.
- The final `build/` is b6's spec, rebuilt with the official command.

## Honest assessment
- The sheet now reads as four recognisable blocks, and parity plus ERC are clean:
  - USB-C input on the left;
  - the charger IC with its passives staircased off each pin;
  - a status-LED/pull-up block bottom left;
  - the boost converter with its enable logic bottom right.
- Supplies point up and grounds down almost everywhere. No part moved after it was placed.
- It is not something an engineer would sign off as-is:
  - two labels overlap pin text on U3's left side;
  - the TS/thermistor corner has overlapping auto-named labels;
  - some captions sit away from their parts;
  - the charger's right side is wide (about 110 mm to the end of the SYS cap bank), because the 2.54 mm pin pitch forces every vertical part further out than the rows it crosses.
- The grammar is good at placing blocks, which `place` with `align` handles well, and at simple one-part legs.
- It is weak on dense ICs. Chains can only leave horizontally, there is one `to` per target, rails never become wires, and label placement on transformed symbols is buggy. A human would fan the pins out with vertical jogs, and the vocabulary cannot say that.
- Cost: about 80 minutes, most of it working out the tool's behaviour rather than the layout.
