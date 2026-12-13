# sch_gd motif-failure → legibility-as-fault-handling — scoping

**Date:** 2026-06-29 · **Branch:** `pcb-pipeline-dev` · **Author:** session follow-on from the
greenfield motif-blocks production-integration verdict.

## Premise (the reframe)
The multi-rail buck fixtures (`tps546c23`, `tps59124`, `tps65263`, `adp5052`, `lmr33630`) ship from
production `sch_gd` with placement lethals (tps546c23 = 3 lethal / 2 hard; tps59124 = **28 lethal**).
This is NOT a comb/decap-bank gap — production's comb is mature and is correctly gated off here (it
regresses or no-ops these boards; see `PRODUCTION_INTEGRATION_VERDICT_2026-06-29.md`). The real cause:

**The schematic specs don't carry the appropriate components for each chip, so the motif structure
fails to be recognized — and the generic fallback that takes over is illegible.** When the motif can't
fire, there is no fault handling: the layout degrades to overlapping pin labels and wires raked across
pin columns. The work to scope is **legibility as a form of fault handling** — a guaranteed-legible
fallback whenever a motif does not (or cannot) organize the layout.

## Evidence — motif structure is absent/unrecognizable, not mis-drawn

**tps546c23 (41-pin IC, all pins one edge).** Every resistor is a generic `10k`; the "motifs" are
single setting/pull resistors, not recognizable structures:
| ref | nets | intended role | recognizable motif? |
|---|---|---|---|
| R1 | VOUT–FB | feedback | **No** — single resistor, no FB→GND bottom leg ⇒ no `fb_divider` |
| R2 | COMP–GND | loop comp | No — single |
| R3 | RT–GND | freq set | No — single |
| R4/R5 | ADDR0/1–GND | address strap | No — single |
| R6/R7/R8 | VIN–PMB_CLK/DATA/ALERT | I²C pull-up | Partially (`pullup` motif) |

Decaps C1–C8 ARE recognized as a bank, but the comb regresses on the 41-pin single-edge part. Result:
`dense_anchor_cluster` (pin labels stacked), `inter_net_wire_crossing`×3, `wire_through_own_power_body`.

**tps59124 (25-pin IC + 4 external FETs, half-bridge).** Components are realistic (26.7k, 13.7k, 75k,
6.8, 100k), but the **external power-stage half-bridge has no schematic-side motif** — `sch_gd` doesn't
model "controller + discrete FETs + boot/inductor commutation" as a placeable structure. The generic
placer crams the 25-pin column and rakes 24 wires across its stubs: `wire_over_pin_stub`×24,
`inter_net_wire_crossing`×4, glyph/annotation overlaps.

## Failure taxonomy — WHY motif structure fails (the "set of items" axis)
- **F1 · Placeholder values** — all-`10k` resistors (tps546c23) ⇒ role recognizers can't tell a divider
  from a pull from a strap; no motif classifies.
- **F2 · Incomplete topology** — a "divider" present as a single resistor (tps546c23 FB) ⇒ the 2-R motif
  never matches.
- **F3 · Out-of-scope structure** — external half-bridge / discrete power stage (tps59124) ⇒ no
  schematic motif exists to claim those parts.
- **F4 · Dense single-edge pin column** — 25–41 pins on one edge ⇒ even where a motif fires (the decap
  bank), it congests; the un-claimed remainder crams.

F1/F2 are *data* problems (the fix could be re-authoring specs with chip-appropriate parts); F3/F4 are
*engine* problems. **Per the directive, the focus is fault handling: assume the motif will fail and make
the fallback legible**, rather than chasing each recognizer.

## The scope — legibility-fault-handling items
Each item is a **legibility floor**: an invariant the generic fallback must satisfy *regardless of
motif success*. Production already DETECTS each of these (the defect kinds below are live scorer
output) — the work is to make the fallback placer/router DRIVE them to zero, i.e. treat the existing
lethal/hard legibility defects as a fault-handling contract on the no-motif path.

- **L1 · Pin-label legibility on dense single-edge ICs** — `dense_anchor_cluster`,
  `pin_text_over_pin_text`, `label_over_pin_text`. The dominant visual failure (41/25 pins, stacked
  labels). Item: when an IC edge carries > K unclaimed pins, guarantee non-overlapping pin/net labels
  (stagger label offsets, alternate sides, or fall to a port-label sheet). *Biggest legibility win.*
- **L2 · No wire over a foreign pin stub (fallback router invariant)** — `wire_over_pin_stub`×24 on
  tps59124. When a net must traverse a pin column, route it clear of the stubs. A hard legibility floor
  on the generic router.
- **L3 · Inter-net crossing reduction on the no-motif path** — `inter_net_wire_crossing` (3 tps546c23,
  4 tps59124). Without a motif to order the fan, the generic placer crosses nets; a crossing-aware
  fallback ordering (the sandbox lane-order lesson, but for `solve_layout` output).
- **L4 · Cluster/annotation legibility** — `annotation_over_foreign_body`, `label_over_annotation`,
  caption overlaps. Generic decap/resistor clusters must keep value/ref text clear.
- **L5 · Glyph legibility on the fallback** — `wire_through_own_power_body` (power glyph pierced by its
  own wire) when no motif places the glyph.
- **L6 · The fault-handling switch + floor (the organizing item)** — (a) detect *motif-miss / low motif
  coverage* (e.g. < X% of an IC's pins claimed by any template) and explicitly enter a "legible generic"
  mode; (b) a **legibility FLOOR gate** that makes L1–L5 the minimum bar on every build — a schematic
  that fails the floor is never shipped, motif or no motif. This is "legibility as fault handling" made
  concrete: the floor always holds; motifs are the *bonus*, not the precondition for a readable sheet.

## Complementary (data-side, secondary per the directive)
- **D1 · Spec appropriateness** — re-author the buck fixtures with chip-appropriate components (real FB
  divider pairs, correct decap roles) so F1/F2 motifs fire. This RAISES the ceiling but does not remove
  the need for L1–L6 (F3/F4 remain). Track separately; the fault-handling floor is the priority.

## Suggested sequencing
1. **L6 floor gate first** (measurement substrate): wire the L1–L5 defect kinds into an explicit
   per-build legibility floor + the motif-coverage trigger. Gives a pass/fail contract before any
   placer change. Low risk (scoring/gating only).
2. **L1 pin-label legibility** (biggest visible win, self-contained on the dense-edge fallback).
3. **L2 wire-over-pin-stub** invariant in the fallback router.
4. **L3/L4/L5** crossing + annotation + glyph floors.
5. **D1** spec re-authoring in parallel (independent track).

## Decisions (user, 2026-06-29)
1. **Floor = HARD gate** — a build below the legibility floor is never shipped. To avoid breaking the
   existing corpus on day one, the gate ratchets: establish a per-fixture BASELINE first, enforce
   "no regression below baseline" as the hard contract, then tighten the floor as L1–L5 land. The
   ultimate target is an absolute floor (zero legibility-class defects on every build).
2. **Both tracks in parallel** — the L-items (fault-handling floor) AND D1 (spec re-authoring with
   chip-appropriate components) proceed together; they compound (D1 raises the ceiling, L-items hold
   the floor for the F3/F4 cases D1 can't fix).
3. **Validation corpus** = the 5 buck fixtures on `pcb-pipeline-dev` (where their goldens exist); they
   become the legibility-floor regression set.

## Starting point: L6 floor gate (this is the first item)
Build the measurement substrate before any placer change:
- **Legibility-defect set** (the floor's currency) — the scorer kinds that are pure readability:
  `dense_anchor_cluster`, `pin_text_over_pin_text`, `label_over_pin_text`, `wire_over_pin_stub`,
  `inter_net_wire_crossing`, `annotation_over_foreign_body`, `label_over_annotation`,
  `wire_through_own_power_body`. (Most are already lethal/hard; the floor names them as a coherent
  legibility contract.)
- **Motif-coverage metric** — fraction of a multi-pin IC's pins claimed by SOME template/motif; low
  coverage is the fault signal that should trip the "legible-generic" fallback mode.
- **Baseline + gate** — measure the floor per fixture, commit the baseline, add a hard
  no-regression gate test on `pcb-pipeline-dev`.

### L6 — SHIPPED (`ba2a6c6c`, 2026-06-29)
`verification/legibility_floor.py` (`LEGIBILITY_KINDS` + counts/regressions) + `tests/
test_legibility_floor.py` (hard no-regression gate + ratchet test) + the 5-buck baseline
(`goldens/sch_gd_emit/legibility_floor_baseline.json`). 10/10 gate tests pass. Measured floor
(default combo = shipped, since every lever regresses/no-ops on the bucks):

| fixture | total | label_over_pin_text | wire_over_pin_stub | crossing | glyph | annot |
|---|--:|--:|--:|--:|--:|--:|
| tps546c23 | 22 | 17 | 0 | 3 | 1 | 1 |
| tps59124 | 57 | 25 | 24 | 4 | 2 | 2 |
| tps65263 | 35 | 21 | 0 | 9 | 3 | 1 |
| adp5052 | 21 | 14 | 0 | 4 | 3 |
| lmr33630 | 10 | 2 | 0 | 4 | 3 | 1 |
| **corpus** | **145** | **79 (54%)** | **24** | **20** | **13** | **9** |

**Data-driven item priority** (by defect mass): **L1 pin-label legibility = 79 (54%)** is the
clear next item — every buck's dominant failure is net labels overlapping the dense pin column.
Then L2 wire_over_pin_stub (24, all tps59124), L3 crossings (20), L5 glyph pierce (13), L4 annot (9).
The slow-marked gate is the hard contract; pre-caching the buck emits would make it fast.

### L6 baseline FINISHED — whole corpus (2026-06-29)
Extended from the 5 bucks to EVERY corpus fixture (golden fixtures use their golden combo = shipped;
golden-less fixtures use the default combo — a conservative upper bound, since the auto-select selector
is improvement-or-no-op, and the default IS the fallback path the floor governs). **33 fixtures
enrolled, 356 legibility defects** (5 fixtures — bq25622, ltm4644, tps25810, tps56a37, tps61235 —
excluded: missing vendor symbol libs in this worktree, the known env gap). Corpus by kind:

| kind | count | % | item |
|---|--:|--:|---|
| `label_over_pin_text` | **180** | **51%** | **L1** |
| `wire_over_pin_stub` | 58 | 16% | L2 |
| `wire_through_own_power_body` | 48 | 13% | L5 |
| `inter_net_wire_crossing` | 31 | 9% | L3 |
| `pin_text_over_pin_text` | 20 | 6% | L1 |
| `dense_anchor_cluster` | 9 | 3% | L1 |
| annotations | 10 | 3% | L4 |

29 of 33 fixtures carry legibility debt (worst: tps7h4012 48, tps59124 57, tps65263 35, tps546c25 34,
four_sided_chip 20 — the last is a SHIPPED golden, so the debt is real, not a default-combo artifact).
**L1 (label/pin text, 209 = 59% combining the three text kinds) is confirmed the dominant item
corpus-wide, not just on the bucks.**

### L1 — step 1: scorer faithfulness (DONE)

The first L1 increment was NOT a placement change — it was a **measurement-faithfulness fix**. The
synthetic stock-chip symbols set `(pin_names (hide yes))`, so KiCad renders **no pin-name text** for
them; their generic `Pin_N` names carry no meaning. But `obstacle_pool_parser` built PIN_TEXT
obstacles for those names anyway, so every net label landing in that (invisible) zone phantom-flagged
`label_over_pin_text` / `pin_text_over_pin_text` — defects on text the renderer never draws. The bulk
of the 180 `label_over_pin_text` mass was phantom.

Fix (MEASUREMENT-ONLY, byte-identical to emission):
- `obstacle_pool_parser._pin_names_hidden()` detects the hide directive; `_lib_symbol_pins` marks
  those pins `names_hidden=True`.
- `build_pool_from_sch(drop_hidden_pin_names=…)` (keyword-only, **default OFF**) skips PIN_TEXT
  obstacles for hidden-name pins. PIN_TIP / PIN_STUB obstacles always register (connectivity is real
  regardless of whether the name text draws).
- `score_schematic` passes `drop_hidden_pin_names=faithful_pin_text`, so only the **faithful** score
  (diagnose / corpus_render) drops the phantoms. The placer/selector pool that drives emission keeps
  it OFF ⇒ **selection & emission stay byte-identical** (verified: clean-tree golden harness 21f/18p
  == with-fix 21f/18p; the 21 are pre-existing missing-lib/golden-less env failures).

Result: **corpus legibility total 356 → 173 (−51%)**, concentrated on the bucks
(tps59124 57→32, tps7h4012 48→29, tps65263 35→14, tps546c25 34→21, tps546c23 22→5). `four_sided_chip`
holds 20→20 — its generic names ARE visibly rendered, so they correctly stay counted (proves the fix
is faithful, not a blanket suppression). The L6 baseline JSON is re-baselined to the new faithful
floor (173) so the ratchet locks at the true low.

**L1 remaining (real debt, next):** the residual 173 is now genuine — `four_sided_chip`'s 20 from
VISIBLE generic names, `wire_over_pin_stub`, and real `inter_net_wire_crossing`. These need actual
label/wire placement work on the dense-edge fallback, not measurement fixes.

### Next (both tracks, per the decision)
- **L1 step 2** — pin/net-label legibility on the dense single-edge column (the residual real debt).
  Self-contained on the label-placement layer.
- **D1** — re-author the buck fixture specs with chip-appropriate components (real FB dividers,
  correct decap/boot roles) so F1/F2 motifs fire; independent track, compounds with L1.
