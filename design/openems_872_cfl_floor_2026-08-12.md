# SR-872 — the CFL floor stops trading resolution away silently

**2026-08-12.** Follow-on to SR-794 (PR SR-906), which bounded the *sliver* merge
and thereby handed the floor pass a denser input, so it collapsed harder than
before. This is the half SR-794 could not fix without a design.

## 1. Why a bounded merge cannot be the answer

The two passes in `build_general_mesh` want opposite things, and SR-794 already
proved it at the call site:

* the **sliver** merge promises *no line moves further than the tolerance*.
  Bounding the transitive chain is what makes that true.
* the **floor** promises *no surviving gap is below the floor*. Bound the span
  and the cluster closes at the cap, so the means it emits land **closer
  together than the floor** — measured on the solar corridor's rebuilt grid at
  0.0224 mm against a 0.03 mm floor.

So the floor kept an unbounded chain and bought its guarantee by collapsing a
whole run to one mean, with displacement bounded only by the cluster span
(12.8 mm on solar's `filled_polygon`). `test_cfl_floor_needs_the_unbounded_chain`
pins that reasoning and still passes — this change does not bound the chain.

## 2. The fix: change what a cluster EMITS, not how it clusters

`apply_min_gap_floor(lines, floor_mm, keep=None)` keeps the unbounded
clustering — that part is load-bearing — and re-emits each cluster as
`floor(span / floor_mm)` **equal intervals** spanning `[lo, hi]`: the most
lines that still clear the floor. A cluster narrower than the floor has no
such subdivision and falls back to its mean.

That fallback is the whole design. It is where the rejected thinning primitive
died, and it is the only place a sub-floor metal feature can live.

### The three properties, jointly

SR-872 requires three at once, where thinning got two:

1. **no surviving gap below the floor.** Within a cluster the pitch is
   `span / floor(span / floor_mm) >= floor_mm` by construction. Between
   clusters, the emitted extremes are *real members* of each cluster and
   consecutive clusters are more than `floor_mm` apart by definition, so
   `lo_B − hi_A > floor_mm`. (Degenerate clusters emit a mean inside
   `[lo, hi]`, which only widens that gap.)
2. **bounded displacement.** Every input line lies within `pitch / 2` of an
   emitted line and `pitch < 2 · floor_mm`, so **no line moves further than
   the floor** — against the mean collapse's bound of the cluster span.
3. **a surviving line inside every metal feature.** Sub-floor clusters — the
   only ones that can sit *inside* a sub-floor feature — still emit their
   MEAN, exactly as today. Wider clusters emit strictly *more* lines than the
   mean did, including both extremes. The survivor set is a **superset** of
   the one every validated result was measured on, which is why this is not
   the thinning trap again: thinning kept a run's FIRST member (0.0 where the
   mean is 0.0145), put the survivor outside a thin polygon, and openEMS
   dropped the metal (`dropped_primitives` + `excitation_covered: False`).

Pinned by `test_min_gap_floor_satisfies_all_three_properties` (5 shapes ×
3 properties), `test_min_gap_floor_beats_the_mean_collapse_it_replaces`, and
`test_min_gap_floor_honours_keep_lines`.

## 3. Measured — SR-872's own bar

solar_charger, `/MCU_Touch_Display_GDEY0213B74-T11/MCU_LPUART_TX` region
(`region_of_net(..., margin_mm=2.0)` = `[136.25, 102.722, 147.42, 110.05]`,
`f_max_hz=5e9`), three trees, one probe, `kicad_mcp.__file__` printed per tree.

**In-plane lines (x/y/z) — the bar is "no coarser than main":**

| plan | main `e614bad8` | SR-794 `a50e6174` | **SR-872** |
|---|---|---|---|
| plain | 66/76/28 | 365/249/28 | 365/249/28 |
| base (`resolve_traces` + `draw_pads`) | **334/205**/54 | 92/77/54 | **364/248**/54 |
| corridor (+ `corridor_net` + `ref_layer`) | **204/151**/54 | 145/138/54 | **359/236**/54 |

Both plans SR-794 regressed are now **finer than main**, not merely restored.

**Cells, and the escalated floor:**

| plan | main | SR-794 | SR-872 |
|---|---|---|---|
| plain | 140 448 (no floor) | 2 544 780 (no floor) | 2 544 780 (no floor) |
| base | 3 697 380 (no floor) | 382 536 (floor res/6) | 4 874 688 (floor res/6) |
| corridor | 1 663 416 (floor 0.03) | 1 080 540 (floor 0.03) | 4 575 096 (floor 0.03) |

**The collapse guard stops firing.** SR-794's base plan reported
`axis 'x': merge collapsed 2,125 forced lines to 22 (1.04%)` and
`axis 'y': 1,933 → 27 (1.40%)`; its corridor plan reported
`axis 'x': 2,166 → 94 (4.34%)`. On SR-872 every plan reports an empty list.
Worth recording because the 08-12 kickoff assumed the guard "currently has
nothing to say only because the thresholds are conservative" — it had plenty
to say; SR-794's own numbers were tripping it.

⚠ These are the numbers on the **healed board** (SR-559 rerouted `+5V` off
In2.Cu). SR-872's issue table was measured before that and reads slightly
differently (main corridor 210/154 vs 204/151 here, SR-794 base 92/79 vs 92/77).
The shape is identical; the board moved.

## 4. The cost, and what it costs SR-872 item 3

The floor is **no longer much of a coarsening lever**, which is the honest
answer to item 3 ("decide whether the floor ladder should exist at all once
the floor stops over-collapsing"). It was only ever a lever *because* it
collapsed:

* corridor 1.66 M (main) / 1.08 M (SR-794) → **4.58 M**;
* base 3.70 M / 0.38 M → **4.87 M**, still escalating to res/6 through 16
  ladder attempts and still buying much less than it used to.

Both fit the 12 M budget, so nothing fails — but the FDTD tier gets
proportionally slower, and a region that used to fit by collapsing will now
honestly report that it does not. That is the trade SR-872 named in advance:
*"or a demonstration that the three are jointly unsatisfiable and the honest
fallback is a smaller region / bigger budget."* They are satisfiable; the
budget is where the cost lands.

The λ ladder's inertness under `resolve_traces` (all 15 rungs clamp to the
finest trace) therefore becomes the next thing to fix, exactly as item 3
anticipated — the floor can no longer paper over it.

## 5. FDTD acceptance

```
24 passed, 9723 deselected in 4258.21s (1:10:58)
tests/test_openems_region.py::test_solar_pad_ports_s21_phase_delay_matches_eps_eff PASSED
```

Same box, same venv, run serially and queued behind SR-906's tier so no two
openEMS users overlapped. (9723 deselected rather than 9716 = the 7 tests this
branch adds; 24 selected either way.)

**That one PASSED is the acceptance, and it is the gate thinning failed.**
`test_solar_pad_ports_s21_phase_delay_matches_eps_eff` asserts
`health["parsed"] and health["healthy"] is not False` and
`r["health"]["trusted"]` — which is exactly where the thinning primitive died,
on `dropped_primitives` + `excitation_covered: False`, because its survivor
landed outside a thin polygon. Property 3 is not merely argued here; the
detector that caught its violation last time ran and stayed quiet, on a
corridor mesh 2.75× denser than the one `main` ships.

### The cost, honestly

The τ test's call time went **1002.87 s → 1658.37 s (+65 %)**, which is the
only cross-run timing here with a mechanism behind it: its corridor plan is
the one that went 1.66 M → 4.58 M cells.

Everything else should be read as contention, not signal.
`test_slot_degrades_and_bridge_recovers` moved 2054.54 s → 973.10 s **in the
other direction** across the same pair of runs, and nothing in this change
touches it. Wall time on this box is load-dependent (the 08-12 kickoff makes
the same point about the 2:09:57 dev-box figure). The number that survives
that caveat is the **tier total, which is flat: 4244 s → 4258 s.** The floor
getting honest did not blow up the lane.

## 6. Corrections to the record

`openems_712_decimation_2026-08-01.md`'s "**Every validated openEMS fixture
mesh is bit-identical** — checked, not assumed, across all 9" is amended at
source: swept across λ/50 at `f_max ∈ {4, 5, 10} GHz` it is **25 of 27** —
`return_path_bridged@4GHz` gains an x-line (109 → 110) and
`via_transition@5GHz` gains one (89 → 90). True at each fixture's own
simulation knobs, which is what the gates run; not true as a general claim.
(The 08-12 kickoff §5 asked for this.)
