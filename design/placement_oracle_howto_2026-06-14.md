# The datasheet-placement oracle — how it works and how it steers placement

**Written 2026-06-14.** Canonical explainer for the placement metric **suite**
(`kicad_mcp/authoring/recipes/placement_suite.py`) that replaced the single-angle
oracle. Companion to the sprint review (`placement_metric_and_architecture_review_
2026-06-13.md`). Read that for *why* (the inversion); this is *what* and *how*.

---

## 1. The job: score "does this placement match the datasheet", honestly

"Does this layout look like the datasheet" is a judgment an eyeball — human or
model — gets wrong, so we need a number to *drive and verify* the match. The first
oracle projected each part to **one number — its angle off the IC** — and gated on
the weighted mean. That metric **inverted**: it scored the loose auto-placement
`0.9°` and the hand-authored GOOD board `8.8°`, ranking the bad layout *above* the
good one. Pushing a part radially outward preserves its angle, so a board that's
2× too spread scores perfectly — the exact failure the user flagged ("placed
properly but with too much spacing").

The fix is **a suite of orthogonal metrics, no single trusted scalar, validated
against a human-judged GOOD board.** Each metric catches a different failure mode;
none is the headline; the corpus gate keeps them honest.

---

## 2. The reference is *derived from* the GOOD board, never hand-guessed

The user hand-authored a GOOD board in KiCad (`tests/datasets/hand_authored_
references/tps61235/good_placement.kicad_pcb`) — complete, datasheet-faithful,
floor-0, DRC-clean. **Their eyeball is the bar.** `derive_gold()` *measures* it
into a reference (`derived_reference.json`):

- **poses** — every part's `(rel-to-IC mm, angle, radius, rotation, active pad,
  active-pad gap)`. The achievable target: same IC, same footprints, so matching
  these is not the "datasheet uses smaller parts" trap.
- **intent** — the structure the eyeball encoded, auto-detected:
  - `columns`: an *interchangeable* cap group on a tight line → the **VOUT output
    caps as a vertical column** (pitch 1.875 mm).
  - `chains`: a net whose members are all resistors with distinct other-nets (a
    true series divider) → the **FB divider** `R5 → R6` (VOUT→FB→GND).
  - `interchangeable`: same footprint + identical net set → the three 22 µF caps
    (so a permutation of them isn't penalised).

Critically, the *previous hand-encoded angles were wrong* (VIN 225° vs the board's
251°, EN 345° vs 2°, L1 180° vs 197°). Deriving from the board removed the guess.

---

## 3. The four metrics

Each lives in `placement_suite.py`, returns a float + a `detail` dict, and carries
its better-direction in `SuiteScore.DIRECTION` so nothing hardcodes "lower wins".

| metric | measures | dir | catches |
|---|---|---|---|
| **M1 pose** | mean per-part displacement (mm) from the gold pose, IC-relative; interchangeable caps matched by optimal assignment | ↓ lower | everything off-position; the looseness the angle metric missed |
| **M2 tightness** | companion-cluster bbox area ÷ Σ courtyard areas — **gold-free** (no reference positions) | ↓ lower | "too much spacing", independent of the gold — a true second opinion |
| **M3 orientation** | fraction of companions whose **active pad** (the one on the IC pin's net) is nearest that pin, with a 0.5 mm **broadside tolerance** | ↑ higher | wrong rotation / pad facing away from its pin |
| **M4 arrangement** | each gold column stays collinear on its axis + each chain keeps its spatial order | ↑ higher | scrambled constellation: broken column, divider out of order |

Two calibrations the corpus **forced** (a metric that fails the GOOD board is
inadmissible):

- **M2 is gold-free on purpose.** It never looks at the reference positions — only
  at how loosely the parts pack relative to their own courtyards. So when M1 (which
  *does* use the gold) and M2 agree that the auto board is worse, that's two
  independent opinions, not one metric double-counted.
- **M3's broadside tolerance.** On the GOOD board the VIN decoupler C1 is *broadside*
  — neither pad clearly faces the VIN pin (4.79 vs 4.64 mm). A naive "active pad must
  be nearest" would wrongly flag the good board. The 0.5 mm band lets near-symmetric
  parts pass, so M3 = 1.0 on GOOD.

---

## 4. The anti-Goodhart gate (why you can trust the numbers)

`tests/test_placement_suite.py` is the contract: **the GOOD board must never score
worse than a BAD, and must strictly win the failure mode that BAD embodies.** A
metric that can't rank the corpus is removed.

Adversaries:
- the **real auto-placement**, built fresh each run (so the gate tracks the *live*
  placer, not a stale fixture);
- **synthetic perturbations** of the GOOD board, each isolating one metric — `loose`
  (scale positions ×1.8), `misorient` (rotate every part 180°), `scramble` (rotate
  each part around the IC by a per-ref angle).

Measured separation:

```
board        m1_pose  m2_tight  m3_orient  m4_arrange
GOOD            0.00     2.39      1.00       1.00
auto            2.66     5.15      1.00       1.00     ← only looseness (M1/M2)
loose           2.96     6.50      1.00       1.00     ← M1/M2
misorient       0.00     2.39      0.50       1.00     ← ONLY M3 (proves orthogonality)
scramble        2.57     2.56      0.50       0.50     ← M1/M3/M4
old angle:    GOOD 8.8°  >  auto 0.9°   (inverted — the test still asserts this)
```

`misorient` moving *only* M3 (M1/M2/M4 unchanged because centroids don't move) is
the proof the metrics measure independent things.

---

## 5. How it steers placement

Today the suite **scores and gates**; the reference also carries everything a
placer needs to be **driven** toward the GOOD board. The loop:

```
GOOD board ──derive_gold──▶ derived_reference.json ──┐
                              (poses + intent)        │ targets
                                                      ▼
                              placer  ──places──▶  candidate board
                                                      │
                              score_suite ◀───────────┘ M1..M4
                                   │
                                   ▼  gate: GOOD ≻ candidate?  +  eyeball vs GOOD
```

Each metric maps to a concrete placement **lever** the driver pulls — the metric
is both the target and the acceptance test for its lever:

| metric | placement lever that satisfies it |
|---|---|
| **M1 pose** | seed each companion at its gold `rel`-to-IC offset (mm), not an angle ray |
| **M2 tightness** | pull companions to the **no-overlap floor** — as tight as the footprints allow (the gold `radius`/pitch, not `base_scale=2.0`) |
| **M3 orientation** | rotate each part so its **active pad faces its IC pin** (the gold `rot` + active-pad fact: SW pad→SW, VOUT pad→VOUT) |
| **M4 arrangement** | realize the **column** (stack the VOUT caps on one axis at the gold pitch) and the **chain** (keep the FB divider's series order) |

This is why the old angle-anchor driver (`datasheet_anchor_offsets`, which honoured
*angle* and inflated *radius* by `base_scale=2.0`) produced the loose auto board:
it pulled the lever M1/M2 don't reward. The next step (sprint §8c step 4) replaces
that driver with one that seeds from the gold pose, tightens to the floor, orients
to the active pad, and forms the column/chain — then re-renders and eyeballs against
the GOOD board, with the suite as the gate.

**Honest status:** scoring + gate are built and green. Driving the placer from the
reference is the next session — the reference and the lever map above are the spec
for it.

---

## 6. Using it

```python
from kicad_mcp.authoring.recipes import placement_suite as ps
from kicad_mcp.authoring.recipes import bind_recipe, library_recipe
from kicad_mcp.authoring.pcb_writer import parse_spec

bound = bind_recipe(parse_spec(spec), library_recipe("tps61235_2layer"))[0]

# derive the gold from a GOOD board (step 0) — or load the frozen JSON
gold = ps.derive_gold(good_pcb, bound, spec, part="TPS61235", source="Fig 39")

# score any candidate board against it
s = ps.score_suite(candidate_pcb, bound, spec, gold)
s.values()   # {'m1_pose_mm':…, 'm2_tightness':…, 'm3_orient':…, 'm4_arrange':…}
s.detail     # per-part / per-structure breakdown for diagnosis
```

The gate (`test_placement_suite.py`) is the worked example: derive, score GOOD vs
adversaries, assert GOOD dominates.

---

## 7. Render evidence

`renders/phase19/placement-oracle-2026-06-14/` (zone-stripped for placement clarity):

- `good.png` — VOUT caps in a tight column above U1, L1 abutting the SW edge,
  compact control cluster, C1 close in. The bar.
- `auto.png` — same column, same orientations, but **everything sprawled ~2×
  farther** from U1: the caps float well north, L1/C1 drift left, the control
  parts scatter SE. The looseness M1/M2 score and the angle metric was blind to.
