# Arm E — solar_charger_charge_and_usb_pd_blk1 (TPS25810 USB-PD source block, 14 parts)

## Final result (build 5)
- Netlist parity: **11 / 11 matched, 0 extra** (exact).
- ERC: **0 errors** (`erc_errors: {}`); nothing to excuse — the undriven inputs (CHG_EN, CHG_HI_EN, CC1, CC2) ship with PWR_FLAGs the tool adds itself.
- Every `draw` entry engaged (8 poses: 7 chains + 1 `place`); `fell_back_to_generic` is U5 only, which is the frame everything else is posed off.
- Build time 5 s per pass; no hangs.
- Files: `build/solar_charger_charge_and_usb_pd_blk1.kicad_sch`, `build/solar_charger_charge_and_usb_pd_blk1.png` (iter5_*.png are the 300 dpi halves I reviewed; iter1..4 are the earlier rounds).

## How the layout is expressed (spec `draw` list)
U5 (TPS25810, inputs left / outputs right in the library symbol) is the frame; everything hangs off its pins.
- **Input decoupling bank** (`anchor U5.2` IN1): `gap 30.48` then `shunt_down` C12 (0.1u), C18 (10u), C16, C17 (47u) at 7.62 pitch — smallest cap nearest the IC. +5V is a power net, so the pose only fixes positions; the power pass draws a +5V glyph / GND glyph per cap.
- **AUX decoupling C19** (+3V0): a `place` left of U5 with `align pin:U5.2=C19.1`, so it sits at the IC end of the same bank row (it is not on +5V, so it cannot ride the +5V chain — see below).
- **R6 REF/REF_RTN**: `anchor U5.10`, `gap 5.08`, `shunt_down R6` with `drop_mm 6.35` so R6.2 lands exactly on the REF_RTN row; the router then closes it with one straight wire. (A `to U5.9` is impossible — same part as the anchor.)
- **C11 on VBUS**: `anchor U5.14`, `gap 15.24` (past the CC1/CC2 label run), `shunt_down`.
- **FAULT_N indicator**: `anchor U5.1`, `gap 27.94`, `shunt_up R22` (pull-up, +3V0 on top), then `series R27` and `series D4` along the row — the classic open-drain LED drawing, anode ending on a +3V0 label. This single chain claims both FAULT_N and Net-(D4-K).
- **Pull-up staircase** R23/R24/R25 on LD_DET_N / UFP_N / CC_POL: `shunt_up` at gaps 58.42 / 66.04 / 73.66 — increasing so no lower row's wire passes under a higher pull-up, and all beyond the LED leg so the FAULT_N row crosses nothing.
- Signal flow: +5V in and enables on the left, VBUS/CC/status outputs on the right; supplies up, GND down; NC pins 16/17 get the tool's no-connect marks.

## Where the tools did NOT do what the spec said
1. **A `place` relative to a chain-posed part lands on that part's PRE-chain position** (build 2: D4 placed `above R27` ended up at the same y as R27, overlapping it). `place` resolves before the solve; the chain moves R27 later. Worked around by placing off U5.
2. **Coincident pads are an occupancy collision.** Trying to stack D4 pad-to-pad on R27's top (build 2) made the whole FAULT_N chain decline silently (R22/R27 fell to generic, the router drew a loop). No rationale is surfaced by `check.py`; I inferred it from the SR-1191 rule.
3. **One foreign-net part declines the whole chain.** Build 3's bank chain carried C19 (+3V0) on the +5V chain: all five caps declined, not just C19. Loud in `layer2` (empty `owns_refs`), but there is no per-step reason in the report.
4. **Power-net wires are never drawn by a pose.** The +5V row wire from IN1 to the bank is dropped; the power pass draws per-pin glyphs instead. So "decoupling next to the pin" can only be approximated by proximity; the +3V0 on C19 is a net *label* (not a glyph) because +3V0 is not a KiCad power symbol name.
5. **Router's own choices I could not override:** (a) the CHG_EN / CHG_HI_EN labels are drawn **vertical** at the pin tips (probe: still vertical with no left-side poses at all — it is not crowding) and run up through the +5V glyph text of IN2/EN; (b) the IN2 +5V glyph is rotated sideways and the pin 2/3/4/6 +5V cluster is a bit of a tangle; (c) the "+3V0" label on AUX overlaps its PWR_FLAG. These are the remaining text overlaps on the sheet; none are in the parts I posed.
6. Nothing drifted: posed positions in the .kicad_sch match the gap arithmetic to the grid.

## Iterations
5 full `check.py` builds (plus 1 throw-away probe build to test whether the vertical labels depended on my poses). Each build ~4-12 s; render+inspect dominated.

## Honest assessment
The right half reads like a datasheet application drawing: VBUS cap on the OUT pins, CC lines labelled, an open-drain FAULT LED leg and a tidy pull-up staircase, with nothing crossing and every pose where I put it. The left half is honest but plainer: the four +5V input caps plus the AUX cap form a glyph-connected decoupling bank rather than being wired to the pins they serve, the +5V glyphs at the four IN/EN pins are the router's and look cluttered, and the two long CHG labels are drawn vertically through that cluster — the one real legibility defect, and not expressible in the grammar. Cost: ~45 min, most of it spent working out the staircase/LED geometry so no row wire crosses a pull-up, and two rounds lost to silent declines (coincident pads, a foreign-net cap) that the grammar does not explain. The sheet is wide (~165 mm) because the LED leg has to precede the staircase on the FAULT_N row; a reviewer would accept it, but would tidy the input-supply corner by hand.
