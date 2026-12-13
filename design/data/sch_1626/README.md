# SR-1626: two whole-sheet blind spots from SR-1548's two-judge baseline

Base: `origin/main` @ `63128741`. Both arms of every routine fixture were re-emitted
through `golden.emit_fixed` (one explicit `_run_once`, recorded combo and `{}`;
`scripts/emit_corpus.py`) and then **re-scored**. Emission is not touched by this
change.

## Item 1: signal_bus_crossing `{}` scores (3, 0, 0, 0). The three LETHALs are REAL.

The current `{}` emit (sha1 `b79d877a35…`) still reads (3, 0, 0, 0) in both lenses:

| kind | where | what is drawn |
|---|---|---|
| `inter_net_wire_overlap` | x = 102.87, y 104.14 to 107.95 (mcu block) | The VCC run from the Cmcu/VCC junction to U1.8 drops down x = 102.87, and the GND run from the GND glyph to U1.5 rises up the same x. For 3.81 mm the VCC wire is drawn entirely on top of the GND wire. The VCC wire's end at (102.87, 104.14) sits mid-span on the GND wire with no junction. |
| `inter_net_wire_overlap` | x = 186.69, y 116.84 to 120.65 (dac block) | The same construction: Cdac's VCC run to U2.8 lies on Cdac's GND run to U2.5 for 3.81 mm. |
| `wire_over_pin_stub` | U2.1, x = 191.77 | D1's run leaves U2.2's tip, steps 1.27 mm *into* the pin band, and climbs x = 191.77 across U2.1's pin line, between its tip and the body. |

`kicad-cli sch export netlist` keeps every net separate: GND {Cdac, Cmcu, U1, U2},
VCC {Cdac, Cmcu, U1, U2}, D0–D3, and Net-(U2-Pin_1..4) for R1–R4 to U2. ERC sees nothing,
because a dotless T does not connect. The 300 dpi render, however, shows one vertical line
joining VCC, GND, U1.5 and U1.8 in the mcu block (and Cdac, VCC, GND, U2.5 and U2.8 in
the dac block). D1's wire also crosses pin 1's stub. So each of the three is the visual
short its kind names. **The ruler is right about `{}`, and the judges missed the
defects.** A collinear overlap disappears into one stroke, which is exactly why a reader
reads it as a connection. Renders are in
`kicad_mcp/renders/schematic/2026-10-04/1626_1605_scorer/` (not committed).

No detector change was made for item 1. The open half of the issue's question (should
the pick's frame-crossing bus wires be priced?) is SR-1605's
`wire_leaves_subsystem_frame`.

## Item 2: led_single_source `{}`, a nameless foreign wire across a power glyph

### Why `detect_overlay_short` misses it

The geometry in the current emit: the PA0/STAT net (U1.5 to R1.1) is drawn as wires only
and runs along y = 88.90. The +3V3 PWR_FLAG's anchor is at (149.86, 90.17); KiCad draws its
stem up to y = 88.90 and the diamond above that. So the STAT wire passes through the
point where the stem meets the diamond, and the stem then reads as tying STAT to the
+3V3 junction below it. The netlist is correct.

`pair_classify._foreign_wire_over_glyph` finds it, and then drops it on purpose:

```python
if detect_ink_overlaps and not wire_nets:   # SR-1536
    return None
```

A wire that no label or glyph colours has an *unknown* net, and SR-1536 decided that
"unknown is not different" (4 hand references grazed a GND glyph's bbox with an
uncoloured wire). With ink off, the same rule prices it LETHAL `wire_over_power_glyph`,
so the hole is specific to the ink frame:

| lens | `{}` lex | pick lex |
|---|---|---|
| production (`score_schematic` defaults, ink ON) | (0, 0, 3, 1): **blind** | (0, 0, 3, 2) |
| production, ink OFF | (1, 0, 3, 1) `wire_over_power_glyph` | (0, 0, 3, 2) |
| eyeball (diagnose) | (0, 1, 0, 1) `wire_through_own_power_body` | (0, 0, 0, 2) |

The eyeball lens already ranks the pick better, through the glyph-pierce rule. That rule
fires first and names the wire "own", which is wrong.

### The rule

`kicad_mcp/authoring/sch/unnamed_glyph_short.py`, kind `unnamed_wire_over_power_glyph`
(LETHAL). The rule replaces "unknown" with a proof. The wire's connected component ends
on pin tips, and the spec says which net each pin is on. It fires when all of the
following hold:

* the wire is uncoloured. A coloured wire is `wire_over_power_glyph`'s, so the two rules
  never double-count.
* the spec nets on its component are non-empty and disjoint from the glyph's own (its
  name plus any spec net on the glyph's anchor component). Without a spec, nothing fires.
* it does not end on the glyph's anchor.
* it touches the glyph's **ink**. For a PWR_FLAG that is the stem and diamond
  (`pwr_flag_glyph_ink`), within 0.1 mm. For any other glyph it is
  `_power_glyph_ink_box`, with interior entry required.

**Reporter-only.** The rule runs only under
`score_schematic(detect_unnamed_glyph_short=True)`, and then only when
`detect_ink_overlaps` and `detect_overlay_short` are both on. It is ON in
`EYEBALL_SCORE_KWARGS` and in `corpus_render.diagnose`. It is OFF in `score_schematic`'s
default, which is the production lens. Every emission-deciding `diagnose` call pins
`ink_overlaps=False` (`glue_stages_refine`, `glue_stages_labels`, `glue_occupancy`,
`glue_divider`, `registry_frames`, `registry_rescue`, and `ship_guard` through
`selection_lens_kwargs`), so the rule never runs in any of them. The kind is not in
`OVERLAY_SHORT_KINDS`, `LEGIBILITY_KINDS` or `RESCUE_KINDS`.

### Census (SR-1546 method): `census.csv`, `hits.json`, `scripts/census.py`

| set | eyeball before | eyeball after | production (unchanged) | production + flag (hypothetical) |
|---|---|---|---|---|
| 101 shipped picks | (6, 49, 222, 540) | (6, 49, 222, 540) | (6, 44, 477, 513) | (6, 44, 477, 513) |
| 101 `{}` arms | +1 LETHAL on led_single_source only | | | +1 on the same sheet |
| 43 hand references | (79, 302, 387, 598) | (88, 302, 387, 598) | (83, 92, 278, 691) | (92, 92, 278, 691) |

* **Corpus: exactly 1 carrier**, led_single_source `{}`, the issue's case. **0 of 101
  shipped picks** carry the kind.
* **Hand references: 9 findings on 4 sheets.** lt8640s has 1, tps546c25 3, tps65263 4 and
  tps7h4012 1. Five were checked at 400 dpi (lt8640s, tps546c25 × 2, tps65263 COMP1, and
  led_single_source). All five are real lookalikes: a GND triangle or PWR_FLAG diamond hangs
  off a foreign wire that runs through its stem tip. One example is the tps65263 COMP1 wire
  running straight through a 22 µF cap's GND stem. None is a bbox graze. Crops are in
  `kicad_mcp/renders/schematic/2026-10-04/1626_census_hits/`.
* **Pinned (emission) frame: identical on 245 of 245 sheets.** That covers every
  emission-deciding call shape, flag on or off.

The production default stays OFF. A flip would add LETHALs to 4 hand references, and the
production column of `hand_reference_scores.json` is ratcheted. That decision belongs to
SR-1817.

### Baselines

* `kicad_mcp/tests/goldens/hand_reference_scores.json` was re-recorded with
  `scripts/score_hand_references.py --update`. The **eyeball** column moved on exactly the
  4 references above, and a `note_1626` records them. The production column and the
  `kinds` maps are byte-identical. The `--update` drops the previous `note_1870` key, as
  that note said it would. Its content lives in the script's docstring.
* `test_calibrate_scorer.py` (the eyeball band-agreement floor),
  `test_hand_reference_score_ledger_1639.py`, `test_demo_regen_canary.py` and
  `test_schematic_inspect_lens_1439.py` all pass unchanged: 30 passed.
* `audit_selector_vlm/baseline.jsonl` was not re-run (see the PR).
