# SR-396 `quad_ic_carrier` — foundation shipped, pose DEFERRED — 2026-07-25

SR-396 is the last open sub-issue of epic SR-384 and the only *structural* one: every
other sub-issue was a fixed topology, this is a **carrier pose**. It ships here as
foundation with the pose deferred — the same shape as SR-402 — because the pose is
measured-declined for a reason that is architectural, not a tuning failure.

## What the issue got right, confirmed concretely

> There is no single owner of "this IC has pins on four sides; here is where each
> companion group goes."

Measured on `four_sided_chip` (16-pin QFN, 4 pins/side, real `_lib_symbols`): both
GPIO pull-ups anchor on pads **1 and 4**, i.e. the *bottom* side — and the generic
force-directed placer drops them wide, with long L-shaped `IO1`/`IO2` runs wrapping
around the body. Nothing in the pipeline knows that a resistor whose anchor pin is
on the bottom edge belongs below the chip.

## Two findings that change how the issue should be read

### 1. The acceptance criterion is partly unsatisfiable as written

> `four_sided_chip` **and** `mcu_quad_decoupling` improve on serialized lex, or the
> change is reverted.

`mcu_quad_decoupling` models its 32-pin chip as a **`Conn_01x33`** — a *single-edge*
placeholder. A ≥3-side carrier correctly sees nothing to do there, and the same
holds for `mcu_decoupling_congestion` and `mcu_dec_bank`. Measured, all three are
byte-identical with the carrier enabled.

**In the entire hand-authored corpus, `four_sided_chip` is the only fixture with a
genuine multi-side symbol.** Any future four-sided-carrier work needs a fixture
built for it — or the held-out boards, where SR-396 says the residue actually lives
(`kit` `[29, 94, 408, 465]`, `tigard` `[4, 26, 80, 255]`).

### 2. `four_sided_chip`'s single HARD is out of a companion carrier's reach

Its one HARD is `power_symbol 'VCC' overlaps annotation '[Value] 100nF'` — a
**decap-side** caption/glyph collision on the right edge. That is
`decoupler`/`comb` territory, which SR-396 itself says to *promote*, not replace. No
amount of companion posing moves that number, so the lex-improvement bar cannot be
cleared by the half of the scope this arc implements.

## What was built

| piece | status |
|---|---|
| recognizer: IC with connected pins on **≥3** axis-quantized sides, ≥8 pins | shipped |
| per-side companion assignment (2-pin non-caps, strict two-node net, far side rail/GND) | shipped |
| occupancy-aware pose via the shared `pose_corridor`, sequential against one pool | shipped, **not selector-reachable** |
| `ctx.placed_so_far` — positions motifs earlier in the pass already chose | shipped (additive) |
| registry `Lever` entry | **deliberately absent** |

Scope boundaries, all deliberate:

* **caps stay `decoupler`'s / `comb`'s.** `comb` already has the per-side
  `oa`/`ca`/`osign`/`rotset` math and per-side supply/GND/pull-up grouping — more
  than the issue's summary suggests. Fighting rank-2 `comb` on its own fixtures for
  no measured gain is the wrong trade.
* **the IC itself is never moved.** No shipped motif repositions a multi-pin IC,
  and moving it would strand every cap `decoupler` already snapped to its old pin
  positions (SR-394's argument).
* **single-edge ICs stay `lane_arbiter`'s**, which explicitly handles that case —
  the ≥3-side gate is exactly the complement.

## Why the pose is deferred — measured

| variant | `four_sided_chip` |
|---|---|
| off (baseline) | `(0, 1, 0, 3)` |
| pose, pool built from `part_at` | `(0, 1, 2, 5)` — +2 `annotation_over_annotation` |
| pose + `placed_so_far` pool patch | `(0, 1, 2, 5)` (unchanged) |
| pose + a caption allowance on the collision box | `(0, 3, 0, 4)` — +2 `wire_through_own_power_body` |

The pose achieves its geometric goal — companions land on their own side with short
stubs instead of wrapping rakes — and then loses on **annotations**.

### Root cause, and the concrete unblocker

**The occupancy pool models bodies, foreign pin tips and stub rays — but not
`Reference`/`Value` captions**, which the serializer places later. A 1.5 mm-wide
resistor body carries a ~5 mm caption pair, so a body-clear corridor is routinely
caption-hostile. Padding the collision box to reserve caption room does not fix it;
it relocates the pose into slots where its own power-glyph stub pierces its own
glyph body — one defect class traded for another, which is the SR-402 / SR-419 cascade
signature.

The fix is for a pose to **place its own captions** rather than leave them to the
generic placer. `Geometry.annotation_hints` already exists for exactly this ("text
anchors the serializer's occupancy-aware annotation placer must HONOR instead of
computing — used by the comb planner to tuck a shared tooth's cap captions into the
body↔rail gaps"), but **`LocalLayout` has no `annotation_hints` field**, so a
`Primitive` cannot emit hints today. Threading
`LocalLayout.annotation_hints → glue → Geometry` is the next step, and it is
plausibly what unblocks the `fb_divider`-family poses too.

## `ctx.placed_so_far` — the reusable seam

`apply_templates` already applies each motif's `placed_mirror` back to
`ctx.part_at` immediately, so a later motif in the same pass sees the mirrored pin
geometry. Positions had no such treatment: `ctx.part_at` still holds a part's
*pre-motif* seed even after an earlier motif has moved it. That is why the carrier's
occupancy pool could not see where `decoupler` had just snapped the four bypass
caps — the measured cause of the `annotation_over_annotation` pair.

`placed_so_far` is the positional twin, and it is **additive on purpose**:
`ctx.part_at` is left untouched, so every pre-SR-396 motif sees exactly what it saw
before and the corpus is byte-identical *by construction*. A consumer that wants the
updated geometry patches its own copy (`quad_ic_carrier._patched_ctx`). Mutating
`part_at` instead would have been the more elegant change and a corpus-wide risk for
no additional benefit.

## Follow-ups

1. **`LocalLayout.annotation_hints`** — the blocker above. Highest-value next step,
   and not specific to SR-396.
2. **A genuine multi-side fixture** (or held-out measurement) — without one, SR-396's
   acceptance criterion cannot be evaluated on more than a single data point.
3. **The `four_sided_chip` right-edge decap HARD** belongs to `decoupler`/`comb`;
   worth its own issue rather than being absorbed into the carrier's scope.
4. `four_sided_chip`'s emit golden is **still red on current `main`** despite SR-473
   being closed (reproduced on a clean checkout; reported on SR-473). Any SR-396 work
   that changes this fixture's emission needs that resolved first, or the baseline
   is unreadable.
