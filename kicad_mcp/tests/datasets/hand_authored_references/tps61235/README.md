# tps61235 — PCB placement reference (SLVSCK4A Fig 39)

The first **PCB-placement** hand-authored reference (the existing corpus entries
are schematic refs). It is the **ground-truth gate** for the datasheet-placement
metric suite — see `design/placement_metric_and_architecture_review_2026-06-13.md`.

## Why
The auto-placement scores ~0.9° on the angle oracle yet is visibly wrong (output
caps too spaced, inductor un-rotated, other parts mis-placed). The metric lies
because it only grades angle-from-IC. The fix: a metric **suite** (pose incl.
radius+rotation, feasible-tightness, orientation, arrangement, connectivity/SI)
**validated against a human-judged GOOD board** — this one. A metric is only
trusted if it ranks GOOD above the programmatic BADs (the loose auto-placement, a
scrambled variant, a mis-oriented variant).

## Files
- `good_placement.kicad_pcb` — **the GOOD board (hand-authored 2026-06-14).** A
  complete datasheet-faithful layout, not just placement: VOUT caps in a tight
  vertical column (N, ~1.85 mm pitch); inductor rotated 90° with its SW pad ~3 mm
  from the SW pin; compact control cluster; B.Cu GND plane + via stitching. Fully
  routed — **0 unconnected, 0 DRC errors** (7 zones / 46 tracks / 45 vias) — so it
  doubles as SI ground truth. This is the bar the metric suite is validated against.
- `derived_reference.json` — **the gold reference DERIVED from the GOOD board**
  (`placement_suite.derive_gold`): each part's measured pose (rel-to-IC, angle,
  radius, rotation, active pad) + the structural intent it encodes — the VOUT
  output caps as a vertical `column`, the FB divider as a series `chain`, the
  three 22µF caps as an `interchangeable` group. NOT hand-guessed — the previous
  hand-encoded `TPS61235_FIG39` angles were wrong (§9 of the review doc). Frozen
  so the suite + its test don't re-read the board each run; `test_placement_suite`
  asserts `derive_gold` still reproduces it.
- `spec.json` — the circuit (TPS61235 boost, 2-layer datasheet variant) the board
  is built from; lets the scaffold be regenerated.
- `good_placement.kicad_pro` / `.kicad_sch` — the project (open the `.kicad_pro`).

## The metric suite (lives in code, validated against this board)
`kicad_mcp/authoring/recipes/placement_suite.py` — four orthogonal metrics, each
corpus-validated to rank this GOOD board above deliberately-worse placements:
`M1` pose (mm off the IC vs the gold), `M2` feasible-tightness (cluster bbox ÷ Σ
courtyard, gold-free), `M3` orientation (active pad faces its pin, with a
broadside tolerance so the GOOD board's broadside VIN cap passes), `M4`
arrangement (the VOUT column stays collinear, the FB chain keeps its order). The
anti-Goodhart gate is `tests/test_placement_suite.py` (GOOD ≻ the real auto-build
+ synthetic loose/mis-oriented/scrambled BADs).

## Reference figure
SLVSCK4A **Figure 39 "Layout Recommendation"** — `tests/datasets/slvsck4a.pdf`
(p27, §11.2). A 2-layer board: top = signals + power copper, bottom = a solid GND
plane via-stitched.

## Status
GOOD board authored + reviewed 2026-06-14 (complete, floor-0, DRC-clean). It
empirically proves the old metric inversion: the angle oracle scores it 8.8° —
*worse* than the loose auto-placement's 0.9° — so that metric ranked bad>good.

**Suite landed 2026-06-14** (`placement_suite.py` + `test_placement_suite.py`):
the reference is now derived FROM this board (`derived_reference.json`), and the
suite ranks it correctly — vs the real auto-placement, M1 pose **0.0 vs 2.66 mm**
and M2 tightness **2.39 vs 5.15** both favour GOOD (the auto board's only failure
is looseness — exactly what the old angle metric was blind to). See
`design/placement_metric_and_architecture_review_2026-06-13.md` §9–10. NEXT: drive
the placer from this reference (tight + column + abut), re-render, eyeball vs GOOD.
