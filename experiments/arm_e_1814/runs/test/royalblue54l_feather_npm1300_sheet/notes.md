# Arm E — royalblue54l_feather_npm1300_sheet (nPM1300 PMIC sheet, 13 parts)

## Final parity and ERC

- Netlist parity: **matched 12 / total 12 / extra 0** (exact) — `build/check_v5.log`.
- ERC errors: **3 × `pin_to_pin`**, all inherent to the given netlist, none fixable
  from the spec (pin→net connections may not change):
  1. U2.1 VOUT1 (power_out) and U2.20 VSYS (power_out) share the VSYS net.
  2. U2.29 LSOUT1 and U2.31 LSOUT2 (both `output`) are tied to GND.
  3. U2.31 LSOUT2 (`output`) meets the GND PWR_FLAG (power_out).
- ERC warnings: 6 × `isolated_pin_label` (ENABLE, SHPHLD, USB.CC1/CC2, NPM1300.INT/SCL/SDA
  — single-pin nets whose other end is on another sheet, as expected), 1 × `lib_symbol_issues`,
  1 × `lib_symbol_mismatch` (the shipped nordic lib symbol, as given).
- No `pin_not_driven` errors: the power pass added PWR_FLAGs where needed.
- Build time: ~2.4 s per pass (first pass 7.3 s). No hang.

## How the layout was expressed (`draw`, 13 entries + `role` on 3 parts)

U2 (nPM1300, 71 × 81 mm symbol) is the only part not posed: it is the sole free part, so its
position is immaterial and everything else is positioned relative to it.

Left of U2 (inputs / interfaces):
- `place D3` left of U2, `mirror: "y"` (so the three cathodes face U2), `align pin:U2.26=D3.3`
  (middle cathode on the LED1 row), gap 20.32. The router draws the three LED nets as wires;
  the 5.08 mm LED pitch vs the 2.54 mm pin pitch is absorbed by two jogs at D3's pin tips.
  The anode gets a VSYS label pointing left.
- `place C5` left of U2 on the VBUS row (`align pin:U2.21=C5.1`), plus a `U2.21 → gap → label`
  chain to force USB.VBUS to label rendering so the port net keeps its name.
- `U2.16 → gap 22.86 → shunt_down R4` (VSET2 resistor, GND glyph below). The net is claimed.

Right of U2 (outputs / rails):
- `place C6` on the VBUSOUT row + `U2.22 → label` (VBUS keeps its name).
- VSYS bank: `place C2` right of U2 on the VOUT1 row, `C3` right of `C2`, `C4` right of `C3`
  (5.08 gaps, pin-row aligned), `role: "filter"` on all three, plus `U2.1 → label`.
- Buck-2 output, one chain anchored on `U2.32` (VOUT2) that claims Net-(JP1-A):
  `gap 5.08 → branch[ shunt_down L1 | gap 5.08 → shunt_down C8 | series JP1 → gap 25.4 →
  shunt_down C1 → gap → label ]`. L1 hangs from the VOUT2 node and its far pad lands exactly
  on the SW2 row 5.08 mm below, so the router closes SW2 with one straight wire.
- `place C11` on the VBAT row + `U2.19 → label` (+BATT keeps its name).

All entries after the first build carry `override: true`.

## Where the tools did NOT do what the spec said

1. **Fired recognizers silently pre-empted poses (v1).** A `bypass_rail` recognizer took
   C6/C8/C11 and `decoupler` took C1/C6/C8/C11, so the VOUT2 chain and the C6/C11 `place`
   entries declined, L1/JP1/C1 landed at the top of the sheet, and VOUT2 ran up to them on a
   40 mm wire. The report only shows this as the recognizer owning the refs; `override: true`
   on every entry fixed it.
2. **A chain cannot claim a net it cannot reach.** VSYS (7 members incl. D3.1 and the two
   top pins) and VDD (U2.12 on the top edge) can only be label-rendered; a `to` into U2 is
   impossible from a U2-anchored chain and a vertical pin cannot anchor. In v2 the VSYS
   chain posed C2–C4 but, since the net was not claimed, its wires were dropped and the
   decoupler clean-up then moved the three caps up next to C6 (text collisions). Switched to
   three `place` entries + `role: "filter"`; they then stayed put.
3. **The router paired VSET1 (GND) with R4.2 (GND) by wire** when R4 hung 15.24 mm out,
   producing a dotless crossing of the VSET2 wire that looks like a 4-way junction. Hanging
   R4 at 22.86 mm made the pass use a glyph instead; nothing in the grammar says which.
4. **Left-pointing net labels render into the symbol body.** Every label on a left-facing
   pin (ENABLE, SHPHLD, USB.CC1/2, NPM1300.*, USB.VBUS, the VSYS on D3's anode) is emitted
   as `(at … 180) (justify left)` and KiCad draws the text rightward over the pin names.
   The serializer's own comment says left-side labels should get `justify right`, but that is
   carried by the `label_outward_justify` lever, which `check.py` does not enable. Not
   expressible from the spec.
5. **PWR_FLAG placement is the power pass's choice**: it put flags on PVSS1, LSIN1, LSIN2,
   VSET1, VBAT and VBUS pins and, depending on a 2.54 mm change in C2's gap, either a GND
   glyph or a sideways flag under C2. The +BATT and USB.VBUS labels sit on top of their flags.
6. **U2's Value text** ("nPM1300-QEXX") is auto-placed left of the body on the GPIO rows;
   with D3 at gap 15.24 it overlapped D3's reference — moving D3 to 20.32 cleared it, but the
   text position itself is not something the spec can set.
7. **Long value**: JP1's `SolderJumper_2_Bridged` (22 chars) is left-justified from the body
   and ran under C1 until the tail gap was raised to 25.4 mm, which pushes C1 to the sheet edge.
8. Net names on 2-member nets a chain wires completely (e.g. Net-(U2-VSET2), Net-(U2-SW2))
   are, by design, not shown — fine for auto-named nets, but it is why the three port rails
   (USB.VBUS, VBUS, +BATT) were done as `place` + forced label rather than as shunts.

Nothing a pose placed drifted; `layer2` shows every entry engaged in the final build and only
U2 "fell back to generic".

## Build iterations

5 specs built (v1 … v5; `build/check_v*.log`), 6 `check.py` runs (v1 twice), plus 4 renders
at 300 dpi for zoomed inspection.

## Honest assessment

The mechanics did what they promise — parity exact every pass, nothing posed drifted, each
build ~2 s — and the final sheet has the structure an engineer expects: USB/LED/I2C on the
left, the buck-2 chain drawn as a real circuit (SW2 → L1 → VOUT2 node → C8, JP1 → VDD → C1)
on the right, the VSYS bank on its pin row, VBUS/+BATT caps on theirs, supplies labelled up
and GND down. But the vocabulary caps what can be drawn: with one `to` per target part and
no `to` into the anchor's own part, every net that returns to the IC (VSYS, VDD, the SW2 loop)
has to be either label-rendered or coaxed through geometry (L1 as a shunt whose far pad
happens to land on the next row). The two visible defects left — labels drawn over the
left-side pin names, and flags/labels stacked on VBAT and VBUS — are tool-side (an unset
lever and the power pass) and cannot be reached from the spec. About 40 minutes of work,
most of it reading the render and learning which recognizer or clean-up had undone a pose.
