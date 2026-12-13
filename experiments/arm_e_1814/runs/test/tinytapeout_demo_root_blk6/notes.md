# Arm E notes — tinytapeout_demo_root_blk6

## Final parity and ERC

- Netlist parity: **9 / 9 partitions matched, 0 extra** (`check.py`, final build 1.6 s).
- ERC errors: **none** (`erc_errors: {}`). `kicad-cli sch erc --severity-all` reports
  only warnings: 8 × `isolated_pin_label` (the single-pin nets `in0..in7`, whose
  other end lives on another sheet), 9 × `lib_symbol_issues` and
  1 × `footprint_link_issues` (the `TinyTapeout:` library is not in this box's
  library table). No `pin_not_driven` at all.
- `layer2`: all 9 `draw` entries **engaged** (the `place` for SW4 plus the 8 chains,
  each owning its resistor and its `Net-(Rn-Pad2)` net); nothing declined, nothing
  fell back to the generic placer; 1 recognizer fired (the user-pose template).

## The circuit

An 8-way DIP switch (SW4, `SW_DIP_x08`, pins 1–8 on the left side and 9–16 on the
right) with a 1 k pull-up to +3V3 on each left-side pin. The right-side pins carry
`in0..in7` off-sheet. Pin→resistor map: 1→R11, 2→R10, 3→R6, 4→R5, 5→R4, 6→R3,
7→R2, 8→R1.

## How the layout was expressed

The drawing is a classic **pull-up ladder**:

- `{"place": "SW4", "relative_to": "sheet", "side": "right", "rotation": 0}` —
  the switch is the one multi-pin part; it sits right of everything with its
  output pins 9–16 facing the sheet's right edge, so the `in*` labels leave to
  the right (signal flow left → right).
- One chain per switch pin, anchored on `SW4.k` (k = 1..8), each
  `[{"gap_mm": G_k}, {"shunt_up": R}]` with `override: true` and `captions: true`.
  The row wire runs left from the pin for `G_k`, the resistor stands up from that
  node with its pin 2 on the row and pin 1 (+3V3) on top, and the generic power
  pass hangs a +3V3 glyph on it — supply up, as required.
- `G_k = 5.08 + (k-1) × 12.7 mm`: a staircase that grows **downward** (pin 1 at
  the top gets the shortest run, pin 8 the longest). That order is what keeps a
  resistor column from ever being crossed: every row above a given column stops
  before reaching it, and the rows below pass underneath the column's own node.
- No resistor needed `drop_mm` or `mirror`: `TinyTapeout:R_Small` is a centred
  symbol (pins at ±2.54), and `shunt_up` put pin 2 on the row and pin 1 above
  correctly on the first try.

Three column pitches were tried and read in the render:

| pitch | result |
|---|---|
| 5.08 mm | ladder correct, but the eight "+3V3" texts almost touch, and the serializer's captions were scattered: "R2" sat above R1's body, R1's "1k" floated to the far left, "R11" ended up next to the SW4 value text. |
| 7.62 mm | "+3V3" texts separated; captions now at a uniform ±3.76 mm from each body — but a 7.62 gap puts "R(k)" visibly **closer to R(k+1)'s body than to its own**, so refs read as belonging to the wrong resistor. |
| **12.7 mm (shipped)** | every Ref/Value is nearer its own body than any neighbour's; no text overlaps anything; +3V3 on top of each resistor; `in0..in7` to the right. The ladder is 89 mm wide for a 9-part sheet — a real cost in compactness, paid for legibility. |

A fourth variant (horizontal `series` resistors on each row, two-column stagger)
was built as a candidate and rejected: the power pass rotated the odd rows'
+3V3 glyphs sideways with their text lying across the row wires — much worse.

## Where the tools did not do what the spec said

1. **`captions: true` had no effect on any chain.** Reading
   `layer2_templates/user_pose.py::_caption_hints`: for a vertical shunt the
   caption band is checked for clearance against the pose's *own* wires, and the
   chain's row wire ends exactly at the resistor column, so the band always
   "touches" it and the hint is withheld. The Ref/Value positions in every build
   are therefore the serializer's occupancy-search defaults (Ref at +3.76 mm
   justify-left, Value at −3.76 mm justify-right on the body's centre row; R1's
   Value went below its body instead). I could not place captions through the
   spec at all; the only lever that reached them was the column pitch.
2. **`in3` gets a 5.08 mm stub before its label** while `in0..in2`, `in4..in7`
   label directly at the pin tip. This is the router's label placement on a
   net my poses never touch; it is identical across every pitch tried, and nothing
   in the `draw` grammar reaches it. Cosmetic only.
3. **A PWR_FLAG + junction appears at the far left**, hung off R1's +3V3 glyph
   by a 5 mm wire. That is the power pass satisfying ERC's `power_pin_not_driven`
   for the +3V3 net — expected and correct, but it is ink I did not ask for and
   could not position.
4. Nothing was declined, nothing was moved by a later clean-up (0 drift: the
   resistor columns sit exactly at the gaps I wrote, 12.7 apart, on their rows),
   and no pose was re-routed. The `place` entry for SW4 engaged; the sheet
   contains no other multi-pin part, so "right of the sheet" only fixes which
   side the staircase grows on.

Things I could not express in the grammar and would have wanted:
- a single +3V3 rail (one vertical wire with one glyph joining all eight pin-1s)
  instead of eight glyphs — the grammar claims a net only when a pose wires every
  member, and a chain cannot wire eight parts to one shared rail;
- a hint for where a part's Ref/Value go (see 1).

## Build iterations

6 builds in total: build 1 (pitch 5.08), build 2 (pitch 7.62 + captions), a
probe build to dump the result dict (no useful diagnostics in it), candidates A
(pitch 12.7) and B (series stagger) built in parallel, and the final build of the
shipped spec (byte-identical to candidate A apart from sheet-path UUIDs). Each
build took 1.6–2.5 s; no hangs.

## Honest assessment

The output is a correct, conventional pull-up-ladder drawing: ERC-clean, exact
parity, supply up, outputs right, no overlapping text, no misleading junctions,
and every part position was mine. The mechanics (wire drawing, net claiming,
power glyphs, labels) worked first time and never fought the spec. Two things
keep it from being the sheet an engineer would draw by hand: eight separate
+3V3 glyphs where one rail would do, and a ladder that is wider than it needs
to be (89 mm) solely because the serializer's caption offsets made a tighter
pitch ambiguous — the one thing I actually wanted to control (caption position)
is the one thing the vocabulary could not reach. The `in3` stub and the stray
PWR_FLAG are small cosmetic tool artefacts outside the author's control.
