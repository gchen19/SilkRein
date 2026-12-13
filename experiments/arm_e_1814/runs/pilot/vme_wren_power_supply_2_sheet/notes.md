# Arm E: vme_wren_power_supply_2_sheet (IRPS5401 4-channel PMIC, 40 parts)

## Final result
- **Parity:** exact. 23/23 spec partitions matched, 0 extra.
- **ERC:** 2 errors, both `pin_to_pin`: IC31 pin 45 (ISEN_A-, output) and pin 46 (ISEN_A+, output) are tied to GND. The spec itself ties them to GND, and the no-`draw` baseline has the same two errors, so no layout can clear them. There are no other ERC errors.
- **Engagement:** every `draw` entry is posed (21 of 21, 0 declined), `fell_back_to_generic: []`. A `Diagnostics` probe shows 0 mm drift on every posed ref.
- **Build time:** 48–55 s for one check.py pass. The no-`draw` baseline took 358 s.
- **Files:** `build/vme_wren_power_supply_2_sheet.kicad_sch` and `.png`, plus the spec. `mkdraw.py` generates the spec's `draw` list and `role` fields and is the readable source of the layout.

## How the layout is expressed
- **IC31:** `place` relative to `sheet`, side left, rotation 0. The symbol is one 142 mm tall box, with inputs and control on the left and the four buck power stages on the right.
- **Right side, one row block per buck channel A–D, drawn identically:**
  - The inductor is placed with `place` relative to IC31, side right, `align: pin:IC31.<PHASE>=L.1`, so it sits level with the switch-node pin.
  - Switch-node chain, anchored at `L.1`: `gap`, then the bootstrap cap goes `shunt_up` so its far pad lands exactly on the BOOT pin row. I chose the PHASE anchor pin so that BOOT is 7.62 mm above it (pin 36/34/9/6). Then a `branch` of `to` steps goes into every PHASE pin. The switch node is fully wired and claimed.
  - Output chain, anchored at `L.2`: three `shunt_down` output caps at 30.48 mm pitch, ordered small to large so the 47-character MURATA value string runs into free space. Then `to IC31.<FB>` closes the feedback loop under the caps. `captions: true`. Rails A, C and D are claimed and fully drawn with wires. MGT_1V8 (channel B) cannot be claimed because it also feeds VIN_LDO on the left side, so it renders as labels.
- **Left side, one chain per function, each hung off its IC pin:**
  - The 8-cap P12V input bank sits in one row off VIN_A, with captions.
  - VDRV: C288 decap, then R213 in series to a 5VREG label.
  - 1V8: C290 lies horizontal.
  - LDO feedback: R215 goes down to GND and R214 up. The 0V85 chain `to`s into R214 and adds the C291 output cap.
  - Separate chains for the VDDIO decap, the ADDR_PROT strap (R216/C292) and the MTP strap (R217/C295).

## Where the tools did not do what the spec said
1. **Wrong shunt drop and rotation for these symbols.** The library symbols put their origin on pad 1 (pads at 0 and 7.62), not at the centre. The shunt verb assumes a centred symbol and drops by half the span, so pads landed ±3.81 mm off the node. Also, because pad 1 *is* the origin, the rotation tie-break always chose 90°, which put GND *above* the cap. The first build had every cap upside down and floating, and the tool raised no warning. My workaround:
   - `drop_mm: 0` plus `mirror: "x"` when pad 1 is on the node;
   - `drop_mm: 7.62` when pad 2 is on the node;
   - `mirror: "y"` on the horizontal C290.
2. **`to` into another pin of the anchor's own part always declines.** The error is "crosses foreign pin tip IC31.<anchor>". `_walk_to` adds every other tip of the target part as foreign, and that includes the anchor pin the chain starts from. So an IC31-anchored chain can never `to` back into IC31. Workaround: anchor the switch-node and output chains on the inductor pads instead.
3. **A `label` step on a fully claimed net emits no label.** `label` only forces label rendering on an unclaimed net. On a claimed net the step is silently dropped. The grammar therefore cannot say "draw it with wires *and* name it". As a result:
   - MGT_1V2, P1V2, MGT_0V9 and P3V3 are drawn but carry no visible rail name. MGT_0V85 only has a name because the PWR_FLAG pass adds one.
   - Any unclaimed net with more than 3 members (P12V, 5VREG, MGT_1V8, P1V8AUX_PG) is always rendered as per-pin labels, whatever the chain geometry says.
4. **Posed caps were moved anyway.** `_spread_decoupler_caps` in `_stage_post_template_placement` re-spaces every part that *looks like* a decoupler so its annotation box clears. It excludes the other owner-sets but not user-posed refs, and it moved posed caps by up to 47 mm. This contradicts the "poses ship where they were drawn" contract. Workaround: I set a per-part `role: "filter"` on the 20 bulk (input and output filter) caps and the 2 strap caps, which takes them out of that pass. `role` ships only as a hidden `Role` property, and parity is unaffected. If a judge counts this as outside "per-part fields", this is the one field I would flag.
5. **Wires the pose drew are rerouted afterwards.** In the left middle, the pose drew straight VDRV (C288 to R213) and MGT_0V85 (node to C291) wires. The final sheet has them rerouted around the long caption text, with detours up and over. The P3V3 wire from VDDIO to C347 also detours up to the PG_C row. Posed *parts* show 0 drift, but posed *wires* are not frozen.
6. **The power pass joins nearby GND pads.** GND pads closer than roughly 10–13 mm get wired together instead of each getting its own glyph. This is how two stacked bank rows got wired into a GND ladder in build3. I fixed most of it by spreading parts out, but C290's GND is still wired to C288's.
7. **Timing trap.** One intermediate spec, in which most poses declined, spent over 15 minutes in `legibility_refine`. I had to kill it and diagnose with `legibility_refine=False` in a side probe. The side probes were diagnostic only; every reported result comes from check.py.
8. **Not expressible:**
   - A second row of the input bank without the power pass wiring the rows together.
   - Caption orientation. Vertical caps get horizontal 23–47 character value strings, which forces 28–30 mm pitch and a very wide sheet.
   - Moving pin-attached labels off the pin numbers. Where the generic label pass puts labels on the left pins, they overprint the pin numbers.

## Iterations
6 check.py builds:
- build0: baseline with no `draw`;
- builds 1–4: iterations;
- `build/`: the final build, byte-identical to build4 apart from UUIDs.

There were also about 7 `_run_once` diagnostic probes (Diagnostics records, per-stage position tracing), including one killed after 15 minutes and one timed out. Total work was about 70 minutes, so over the 60-minute budget.

## Honest assessment
**What reads well:**
- The right half is a good buck-converter drawing. Each of the four channels reads PHASE → inductor → output caps to GND. The boot cap stands between the BOOT and PHASE pins, and the feedback line returns under the caps to FB_x. All of it is wired, with no labels and no overlapping text.
- The input bank is a clean labelled row with a GND glyph on each cap.
- Parity and ERC match the baseline's floor.

**What is weak:**
- The output rails A, C and D carry no rail name, which a reviewer would want. The grammar cannot express it (item 3).
- The left-middle cluster (VDRV, 1V8, LDO divider) has rerouted wire detours, a wired GND between C288 and C290, and caption/text overlap (R213's value over C288; R214/R215 values stacked).
- P3V3's wire detours.
- Labels on the left IC pins overprint the pin numbers.
- The sheet is wide, about 370 mm, because the value strings are long.

**Cost:** about 70 minutes of agent time and roughly 13 emits, much of it spent diagnosing the four tool defects above rather than on layout decisions.
