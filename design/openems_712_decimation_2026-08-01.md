# SR-712 slice 2 — decimation cannot unblock the exporter, and the mesher had a silent hole

**2026-08-01.** Slice 1 (`openems_712_filled_polygon_2026-08-01.md`) landed the
fill-aware parse and the coverage consumers, and named fill **decimation** as
the prerequisite for the exporter half. This is that study. It ends somewhere
other than where it started.

## 1. Naive decimation does not degrade — it corrupts

The obvious filter ("drop a vertex if it lies within `tol` of the chord between
its neighbours") chains its own error: each kept vertex becomes the anchor for
the next test, so deviation accumulates without bound. Measured on real fills:

| tol (µm) | solar_charger vertices kept | area error | antenna board area error |
|---:|---:|---:|---:|
| 0 (exact collinear) | 95.1 % | 0.0000 % | 0.0000 % |
| 10 | 57.2 % | 0.031 % | **84.9 %** |
| 25 | 31.4 % | **34.9 %** | **88.4 %** |
| 50 | 20.3 % | **36.5 %** | **88.6 %** |

Those are not lossy approximations, they are broken rings: thin features
(relief spokes, narrow necks) collapse and the boundary self-intersects, so the
shoelace area goes wherever it likes. **Anything that decimates fills has to
bound its error against the original curve, not against its own output.**

Note also the first row: only ~5 % of fill vertices are exactly collinear, so
there is no free lossless win to be had.

## 2. Ramer–Douglas–Peucker behaves, and still cannot get there

RDP bounds deviation against the original chord, and it shows:

**tag_pcb_antenna** (3 650 vertices)

| tol (µm) | kept | area error | max **outward** excursion |
|---:|---:|---:|---:|
| 1 | 57.7 % | 0.0000 % | 0.8 µm |
| 5 | 44.4 % | 0.0019 % | 4.6 µm |
| 10 | 38.4 % | 0.0332 % | 9.6 µm |
| 25 | 23.4 % | 0.0349 % | 24.3 µm |
| 50 | 16.3 % | 0.0089 % | 49.0 µm |

Graceful, and the outward excursion tracks the tolerance exactly — which is the
number that decides safety, because copper moving *outward* is what can bridge
a clearance gap and short a trace to the pour (the failure the exact geometry
exists to prevent). An inward-only variant is available if a hard guarantee is
ever wanted rather than a bound.

**solar_charger** (35 981 vertices), pushed until the tolerance is absurd:

| tol (µm) | vertices | kept | area error | worst single polygon |
|---:|---:|---:|---:|---:|
| 50 | 9 391 | 26.1 % | 0.14 % | 3 143 |
| 100 | 6 834 | 19.0 % | 0.12 % | 2 349 |
| 200 | 4 616 | 12.8 % | 0.04 % | 1 554 |
| **290** (a whole mesh cell at 10 GHz) | 3 558 | 9.9 % | 0.24 % | **1 137** |

**Even at one full mesh cell of tolerance the board still carries 3 558
vertices.** At the exporter's current policy — every zone vertex becomes a
forced mesh edge, and `add_edge` emits three lines per edge (the edge plus its
two thirds-rule straddles) — that is ~10 700 forced lines per axis, from a
simplification so coarse it has stopped describing the clearance structures the
fill was read for in the first place.

**Geometry decimation alone can never make this meshable.** The blocker is not
the vertex count, it is `edges_x.update(px for px, _ in z.outline)` — a policy
that is right for outlines (4–14 vertices, every one a real feature) and
meaningless for fills.

## 3. What the study actually found: an unbounded merge

Following the forced lines through `merge_close_lines` produced a result that
made no sense — the *fill* geometry yielded **fewer** distinct mesh lines than
the outline:

```
outline (today):    129 vertices →    387 forced lines → 149 x / 132 y
fill (exact):     35 981 vertices → 107 943 forced lines → 146 x /  23 y   (?!)
```

23 y-lines for a board that needs thousands. The cause is transitive
clustering: `merge_close_lines` chains any run of lines whose *consecutive*
gaps are ≤ tol, with no bound on how far the run reaches. On dense input:

```
merge tol = 14.29 µm  →  23 clusters
largest cluster: span 25.701 mm, from 52 153 lines  (86.73 → 112.43)
board y extent  ~27.3 mm
```

**One cluster swallowed 94 % of the board and was replaced by a single line at
its mean.** The mesh does not blow its cell budget — it silently becomes
146×23×15 instead of millions of cells. A fast, plausible, entirely wrong
model, with no error and no warning: the SR-288 / SR-583 / SR-727 failure class
exactly.

It also breaks the function's own documented promise. `729325da`'s commit
message — the same commit that caused SR-727 — justified the change with "line
moves ≤ tol/2 ≈ 7 µm ≈ λ_g/2000 at 10 GHz". Transitive chaining makes that
false; the measured worst case is a **25.7 mm** move.

### The fix, and why it is opt-in

`merge_close_lines(..., max_span_mm=…)`: a cluster closes on a real gap *or*
when extending it would move a member further than the bound allows. **The
default stays unbounded** — see below; the flip is filed as **SR-794**.

* **Every validated openEMS fixture mesh is bit-identical at its own
  simulation knobs** — checked, not assumed, across all 9
  (`microstrip_50ohm`, `plane_pair`, `coupled_lines_diff`,
  `return_path_solid/slot/bridged`, `via_transition`, `via_fence`,
  `stub_notch`). Real forced-line sets are sparse enough that no chain ever
  exceeded the tolerance; only dense input was ever affected.

  ⚠ **Corrected (SR-872, 2026-08-12): that is not true as a general claim.**
  Swept across λ/50 at f_max ∈ {4, 5, 10} GHz it is **25 of 27**, not 27 of
  27: `return_path_bridged@4GHz` gains an x-line (109 → 110) and
  `via_transition@5GHz` gains one (89 → 90). The sentence above holds at the
  knobs each fixture actually simulates at, which is what the gates run — but
  "bit-identical" was carrying more weight than it earned. Measured in
  `openems_794_merge_span_bound_2026-08-04.md`; corrected here at source.
* On the dense fill set: 23 → **1 780** y-lines, max line displacement
  **10.34 µm** against a 14.29 µm tolerance. The invariant holds.
* Both existing unit tests now pin the old behaviour *and* the new guarantee.
* It partially subsumes `keep`: the SR-288 corridor-lattice collapse no longer
  needs `keep` to be stopped. `keep` still buys what the bound cannot — a
  forced line staying *exactly* where the caller put it, not merely near it.

After the fix, fills on solar_charger produce ~1 780 × ~1 800 × 15 ≈ 48 M cells
— over the 12 M budget, and now it says so **loudly**, which is the whole point.

**But it cannot be the default yet.** With the bound on, solar_charger's
*region planner* stops fitting: `test_plan_region_mesh_fits_solar_net_region`
finds no ladder rung (22.9 M cells at the first) and
`test_plan_region_mesh_corridor_lattice_fits_budget` reads 2 469 852 cells
against a < 1 000 000 expectation. Those plans have been fitting their budget
partly **by** this collapse — the extracted regions have been under-resolved,
and SR-288's launch-fidelity lane was calibrated on top of that. Flipping the
default means re-validating that lane and re-tuning the ladder: real work,
deliberately not smuggled into a mesh-helper change. Filed as **SR-794**, which
blocks the exporter half of SR-712.

## 4. Where this leaves the exporter half of SR-712

Not blocked on decimation. Blocked on a **forced-line policy for fills**, which
is a different and more tractable problem: the pour is a large conductor whose
boundary detail is mostly sub-cell, and the lines that matter are the ones near
the net under test — which `plan_region_mesh`'s corridor lattice already knows
how to place. Sketch, for whoever picks this up:

1. Draw the fill polygons as exact geometry (`AddLinPoly`) — cheap, no mesh cost.
2. Do **not** force a line per fill vertex. Force lines only from fill boundary
   features within the region of interest, and let the rest rasterize on the
   background grid.
3. Gate it on the pre-solve PEC-connectivity check (`openems/diagnose.py`),
   which is exactly the instrument for "did rasterization short or sever
   anything" — the risk this policy trades against.
4. Validate against SR-583's criterion: the vendor reference antenna's S11
   resonance must not move.

RDP stays useful as a second-order reduction once the policy is right, and its
characterization above is the calibration for picking a tolerance. It is not
shipped here — there is no caller yet, and unused API is how the exporter got
four overlapping clearance reconstructions in the first place.

## 5. Carried forward

* **A silent collapse is worse than a budget error.** The mesher had no lower
  guard: it will happily build 23 lines for a board that needs thousands. If a
  simplification can reduce a model by 3 orders of magnitude, something must
  notice out loud.
* **Check the invariant a function claims, not just the one it implements.**
  The ≤ tol/2 promise was in the commit message, never in the code, and was
  false by six orders of magnitude on input nobody had tried yet.
* **A number that comes out better than expected is a bug report.** Fills
  producing *fewer* mesh lines than outlines was the tell; the tempting reading
  was "the merge is doing a great job".
