# SR-1503 — a glyph's pin on a wire's interior: the relocate pass was the writer, and the placer-side refusal is net-negative

**2026-09-08.** Successor to `design/sch_gd_1274_glyph_on_trunk_2026-09-06.md`
(§3 there: "the fix belongs in placement"). This note is the measurement that
says WHICH placer, because the answer was not the one the issue named.

## 1. Premise on `main` @ `e5ed584e`

`bus_with_third_consumer`, recorded combo `{CAO, pin_anchor, port_labels}`
plus `label_outward_justify`: the VCC glyph ships at `(97.79, 109.22)`,
strictly inside its own trunk `95.25 → 100.33` at the same y. Exemption-free
`detect_wire_hygiene` counts **1** `wire_over_foreign_pin` (it was 2 when
SR-1503 was filed; SR-1441 dedupes the coincident PWR_FLAG tip since). That one
graze is the whole reason `_override_holds` declines the LOJ rescue rung.

## 2. Who writes that position (a `PowerSym.__setattr__` trap)

```
_place_power_keepout        None            -> (99.06, 114.3)    an L-stub, clear
serialize._relocate_pierced_glyphs  (99.06,114.3) -> (99.06,109.22)   straight, ON the trunk  ← kept
legibility_refine._translate_cap    …translate/revert cycles, net zero…
```

The placer did the right thing. The serializer's pierce-relocate pass then
moved the glyph straight onto the trunk: it was clearing a
`wire_through_own_power_body` at the L-stub position, and its score gate reads
the PRODUCTION scorer, which exempts a same-net graze — so "pin in the middle
of its own wire" scored as nothing. (SR-1274's note said this pass "returns
before looking" — that was true of its TRIGGER on the shipped frame; it is
the pass's *candidate* that lands on the trunk.)

⚠ The first version of the fix "worked" because the relocate pass raised a
`NameError` that `serialize`'s `except Exception` swallowed, which happens to
leave the placer's clear position in place. `prove_the_code_path_runs`.

## 3. Two refusals, three arms, whole corpus at recorded combos

One shared rule — `wire_hygiene.pin_on_segment_interior`: the detector's own
test (`_point_near_segment` within `_PIN_NEAR_MM`, endpoints exempt, net-blind)
— wired into (a) `_place_power_keepout` via a new `wire_segs=` kwarg from
`glue`, and (b) `_relocate_pierced_glyphs`' candidate pre-filter.

| arm | fast emit goldens | target (btc + LOJ) prod / diag |
|---|---|---|
| main | 101/101 | (0,0,0,5) / (0,0,3,5) with **wofp 1** |
| (a)+(b) | **7 movers** | (0,0,0,5) / (0,0,3,5), wofp 0 |
| (a) placer only | same 7 movers | wofp 0 |
| **(b) relocate only** | **101/101** | (0,0,0,5) / (0,0,3,5), wofp 0 |

The seven movers under (a), scored at their recorded combos, joined per fixture
against a clean-`main` worktree (every golden reproduces `main`'s emit):

| fixture | prod main → fix | diag main → fix | what moved |
|---|---|---|---|
| hysteresis_comparator | (0,0,4,2) → (0,0,4,**0**) | (0,0,0,4) → (0,0,0,**2**) | VSENSE glyph de-stubbed onto its pin — a win, but two-sided floor red |
| debug_header_bdm26 | = | = ; wofp 1→0 | +3V3 glyph straight → L |
| tps61088 | = | = ; wofp 1→0 (placer-only arm: HARD 7→**8**) | GND glyph straight → L |
| dual_ldo_power_tree, lt8640 | = | = | lateral glyph moves |
| signal_chain_3block | = | (0,6,0,3) → (0,6,**1**,3) | `[Value] 10uF` over `[Value] 100nF` — the moved GND stub pushed a caption |
| max38641 | (0,0,0,11) → (0,0,0,**12**) | (0,4,2,9) → (0,4,1,10) | cap anchors moved (refine cascade); `power_symbol GND on Device:C pin axis` |

`_SOFT_COSMETIC_FLOOR` reds under (a): hysteresis_comparator (improvement,
two-sided), max38641 (rise). The issue's acceptance ("no corpus fixture's
recorded soft/cosmetic floor rises") fails on max38641 under the placer-side
refusal and holds under the relocate-side one. The placer refusal also cascades
on the TARGET: with the glyph refused off the straight tier the placer picks
the "up" lateral, `legibility_refine` then nudges Cmcu (+1.27 y, −1.27 x), and
the orthogonalizer turns the resulting diagonal into a 15 mm dogleg loop.

**Shipped: (b) only.** The placer-side refusal is measured, not lost — it is
the follow-up if hysteresis/debug_header/tps61088's wofp wins are wanted, and
it needs its own cascade work (signal_chain_3block's caption, max38641's
anchors) first.

## 4. What the shipped change does to the corpus

* fast emit goldens at recorded combos: 101/101 byte-identical;
* `bus_with_third_consumer`: the selector now composes `label_outward_justify`
  — combo + canon re-recorded, prod (0,0,0,7) → (0,0,0,5), diag (0,0,11,7) →
  (0,0,3,5), the D0..D3 pin labels come clear (render:
  `kicad_mcp/renders/schematic/2026-09-08/1503-btc-glyph-on-trunk-relocate-only/`);
* ⚠ that same pick carries a routing loop the rulers do not price — filed as
  **SR-1543** (`legibility_refine` nudge → diagonal → 15 mm dogleg). The
  relocate-only arm does NOT cause it (the main-tree LOJ arm has no loop only
  because the glyph on the trunk kept the wire straight); it is what the LOJ
  pick looks like on this fixture today.

## 5. Traps

* `serialize`'s pierce-relocate pass runs INSIDE `_run_once` too (via the
  scoring serializations) and mutates the live `PowerSym` objects — a
  `__setattr__` trap on the IR dataclass is the cheapest way to find a writer.
* A refusal in the placer is not "the same fix, earlier": every later pass
  (refine, orthogonalizer, annotation placer) re-decides on the new footprint.
  Measure the placer arm and the serializer arm separately before choosing.
* `test_corpus_soft_cosmetic_floor` is TWO-SIDED: an improvement is red too.
