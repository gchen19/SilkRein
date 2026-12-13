# EXP-G — pin-text-aware escape routing (close the soft gap to gold)

Date: 2026-05-28. Base: `schematic-gd @ b129a9d` (EXP-A..F shipped).
Companion: `exp_results/SESSION_HANDOFF.md`, this round's result file
`exp_results/EXP-G.md`.

This doc records (1) the scoping that **disqualifies the open EXP-7
"feed-the-pool-into-placement" follow-up**, and (2) the spec for the work that
*does* close the remaining gap: pin-text-aware escape routing.

---

## 1. Scoping — why placement is the wrong lever (EXP-7 follow-up CLOSED)

The handoff's open follow-up #3 was "revisit EXP-7 pool→placement now that the
area-weighted metric (EXP-A) and bbox correctness (EXP-E) are trustworthy." I
re-ran the per-kind breakdown of every residual SOFT/COSMETIC violation on the
**corrected** tree (post-EXP-E/F), and on the hand-wired gold, to see whether
EXP-7's "spreading lengthens wires" verdict survives the measurement fixes.

It does — and it's stronger now that the bboxes are right.

### Residual soft/cosmetic, by kind (corpus totals, 8 fixtures)

| kind                     | tier     | ours | gold | reducible Δ |
|--------------------------|----------|-----:|-----:|------------:|
| `wire_over_pin_text`     | SOFT     |   80 |   60 |     **+20** |
| `sub_threshold_graze`    | COSMETIC |   25 |    7 |     **+18** |
| everything else          | —        | ~16  | ~5   |        ~11  |

The entire gap-to-gold is **wires grazing pin-number/name text inside dense IC
pin fields** plus sub-0.5 mm² near-misses — *routing artifacts inside the pin
field*, not part-proximity crowding. Spreading parts apart (EXP-7) lengthens
wires → MORE pin-text crossings. EXP-7 measured this net-negative four ways at
the round-1 base; with EXP-E's corrected bboxes the dominant term is now
measured *accurately* and it is still 81% of the soft bulk.

### The reducible gap is small AND concentrated

Gold *itself* carries 60 `wire_over_pin_text` — a wire reaching a dense IC pin
necessarily grazes neighbouring pin-text en route; it is largely inherent. The
true reducible delta is **+20 across the whole corpus (~2.5/fixture)**, lopsided:

| fixture     | bq25622 | clc | crystal_rot | dual_ldo | four_sided | mcu | opamp | sig_bus |
|-------------|--------:|----:|------------:|---------:|-----------:|----:|------:|--------:|
| ours − gold |  **+10**| **+6**|         0 |       +3 |         −2 |  −1 |    +2 |      +2 |

**bq25622 (+10) and crystal_load_caps (+6) are 80% of the entire gap.** On 4 of
8 fixtures we are already at or below gold. `sub_threshold_graze` (+18) is
sub-0.5 mm² near-invisible grazes — lowest-value target on the board; not chased
here (a scorer-threshold decision, not a layout one).

### Verdict
**EXP-7 (placement spreading) is DISQUALIFIED — re-confirmed on the corrected
tree.** The mechanism stays gated at weight 0. The lever is **per-pin escape
routing**, not placement. This avoids the placement-cascade trap that has now
sunk three experiments (EXP-6 joint solver, EXP-7 pool-feed, the older
`power_avoid_wires`).

---

## 2. EXP-G spec — pin-text-aware escape reroute

### Goal
Drive `wire_over_pin_text` toward the gold bar on the two dense offenders
(bq25622 +10, crystal_load_caps +6) by rerouting signal-net wire runs to dodge
*foreign* pin-text en route, **without lengthening wires globally** and
**without raising the lethal/HARD/SOFT floor on any fixture**.

### Where it slots in
A new LAST-actor pass `resolve_pin_text_grazes` in
`layer1_geometry/wire_cleanup.py`, wired into `glue.run_on_spec`'s `wire_hygiene`
block **after** the EXP-F uncross pass, **gated independently** (its own
snapshot + serialize + score). This mirrors the proven EXP-D/EXP-F structure;
do not fold it into another pass's gate (EXP-F learned that folding lets a bad
actor revert a good one's work).

### Metric alignment (critical)
`WIRE_OVER_PIN_TEXT` in the scorer is a pure **bbox ∩ bbox** overlap: a wire
segment (inflated to ±0.05 mm thickness, `make_wire_obstacle`) overlapping a
pin-text bbox by ANY area, **net-blind**. The internal greedy heuristic mirrors
this exactly using `_bbox_overlap` on the segment bbox vs each pin-text bbox —
so a reduction in the heuristic count correlates with a reduction in the scored
metric. No own-net exemption (the scorer has none).

### Pin-text bbox source (DRY, EXP-E-correct)
Part positions are FIXED during wire cleanup, so pin-text geometry is invariant
across the pass. Compute it ONCE: serialize the current geometry to a temp
`.kicad_sch`, `build_pool_from_sch`, and take
`[ob.bbox for ob in pool.iter_kind(Kind.PIN_TEXT)]`. This reuses the
EXP-E-corrected parser geometry verbatim — no re-derivation of pin-text math at
the glue layer.

### The pass (algorithm)
For each **signal-net** run (`_build_runs`; power runs are obstacles only, never
moved — their endpoints are placer-owned symbol anchors):

1. Count the run's pin-text grazes = Σ over its segments of pin-text bboxes the
   segment bbox overlaps. If 0, skip.
2. Try alternate orthogonal shapes between the run's FIXED pin endpoints via the
   EXP-F `_crossing_candidates` fan (pin-escape shapes + the fine
   ±{2.54..19.05} mm 2-bend detour fan that can thread a dense pin field).
3. Accept the first candidate that **reduces this run's graze count** AND is
   `_polyline_clean` (body / foreign-pin / collinear clean) AND does **not raise
   this run's wire-wire crossing count** against the full segment set (so a soft
   graze is never traded for a soft crossing).
4. Run to a fixed point (≤4 sweeps) — rerouting run A changes run B's obstacle
   set, exactly as EXP-F.

Endpoints (pin tips) never move → ERC connectivity preserved.

### Gate (stronger than EXP-D/F)
EXP-D/F revert iff lethal/HARD rose (soft allowed to drift). EXP-G's *purpose*
is to reduce soft, so it gates harder: **revert iff lethal OR hard OR soft rose
(`after_lex[:3] > before_lex[:3]` elementwise).** This makes EXP-G strictly
soft-improving-or-neutral — it can only close the gap, never widen it. A trailing
`dedup_collinear` cleans any same-net overlap a reroute introduces.

### Invariants (tests/test_sch_gd_scaffold.py)
- `wire_over_pin_text` per fixture ≤ a `_WIRE_OVER_PIN_TEXT_CEIL` ratchet,
  tightened for bq25622 + crystal_load_caps to whatever EXP-G achieves; held at
  baseline elsewhere (the avoidable grazes can't regress).
- The EXP-D trio (`wire_through_body` = 0, etc.) and EXP-F `wire_wire_crossing`
  ceilings unchanged — EXP-G must not regress them.
- `_GD_FLOOR` in `test_sch_gd_scorecard.py` updated only for fixtures whose
  serialized SOFT slot strictly drops (lock in the win); lethal/HARD held.

### Expected payoff
~+16 of the +20 closes on bq25622 + crystal_load_caps. The remaining ~+4
(dual_ldo, opamp, sig_bus) is small and may resist (power-bank-boxed runs); not
forced. `sub_threshold_graze` left alone.

### Risk
Low. Same gated last-actor pattern as EXP-D/F; fixed endpoints → ERC-safe; the
soft-not-rising gate guarantees no regression. The only novel cost is one extra
serialize+pool-build to harvest pin-text bboxes (parts fixed → computed once).

### Deliverables
- `exp_results/EXP-G.md` — result writeup (before/after per fixture vs gold).
- Date-stamped renders + bbox overlays: `renders/exp_g_overlay_20260528/`.
- `scripts/exp_g_audit.py` — pin-text-graze measurement (ours vs gold).
