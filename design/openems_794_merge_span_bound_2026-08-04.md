# SR-794 — turning the merge span bound on, and what it took

**2026-08-04.** `merge_close_lines`' transitive chain is now bounded by
default. The bound itself was already written (SR-712 slice 2, PR SR-795); this is
the flip and the four things that had to move with it. Two of them were not in
the issue.

## 1. What flipping the default actually broke

The issue predicted the blast radius from the 08-01 measurement. Re-measured on
today's `main` (`2b723947`), the numbers reconcile but **the two region
failures were attributed to the wrong tests**:

| test | issue said | measured |
|---|---|---|
| `test_plan_region_mesh_fits_solar_net_region` | "no ladder rung fits (22.9 M)" | **fits**, at 2 469 852 cells against a `< 1_000_000` assertion |
| `test_plan_region_mesh_corridor_lattice_fits_budget` | "2 469 852 cells vs < 1 M" | its `base` plan finds **no fitting rung** — 22.9 M at the first |

Same two numbers, swapped. Worth stating because the fixes are different: one
is a stale threshold, the other is a planner that cannot coarsen.

Three `test_openems_mesh` unit tests also pinned the old default. Expected —
they are the tests that documented it.

## 2. The λ ladder is inert under `resolve_traces`

`plan_region_mesh` walks λ/50 → λ/20 crossed with three background multipliers
and calls that a coarsening ladder. With `resolve_traces=True` it is not one.
The resolution clamps to the finest trace in the region on *every* rung, so all
fifteen compute the same resolution and the same mesh:

```
lambda_frac  bg_mult  resolution_mm  estimated_cells
50           5.0      0.2            22 968 036
50           8.0      0.2            21 188 800
50          12.0      0.2            20 738 368
40 … 20      (identical to the three rows above, five times over)
```

Fifteen rungs, three distinct meshes, a 10 % spread, against a 12 M budget. The
plan does not fail because the region is too dense for every rung — it fails
because there is only one rung wearing five hats.

The lever that moves the count is the **CFL floor**, and by a lot:

```
min_gap    cells (solar PGOOD region, resolve_traces + draw_pads)
none       22 968 036   (no rung fits)
res/6       3 462 102
res/4       1 822 176
res/2         632 772
```

So the ladder gains a third dimension, walked **outermost** — every (λ, bg)
combination is tried with no floor before any fidelity is traded for one:
`DEFAULT_MIN_GAP_FRAC_LADDER = (None, 1/6, 1/4, 1/2)`. An escalated floor lands
in `warnings`, not just in the attempt log, because it is a real trade:
in-plane gaps below the floor are merged away.

It is also the *right* lever. Coarsening λ instead would trade exactly what
`resolve_traces` exists to protect — a mesh coarser than the trace staircases
thin copper into disconnected islands, the measured fake series-capacitor S21.
The floor trades local edge fidelity for a timestep bounded by the z-stack,
which is a bound you want anyway.

While in there: rungs that compute identical knobs are now meshed once and
their verdict reused (`same_mesh_as_rung` in the attempt row). The degenerate
walk above went from 15 exports+meshes to 4.

## 3. The floor and the merge have incompatible contracts

**This is the part the issue did not predict, and it is the interesting one.**

The corridor test rebuilds the planned grid and asserts no in-plane gap
undercuts the CFL floor. With the bound on it failed:

```
assert 0.02242045464208786 >= (0.03 - 1e-06)
```

The floor pass was a second `merge_close_lines` at the coarser tolerance, and
its guarantee **depended on the unbounded chain**. A run of lines each just
under the floor apart only satisfies "no gap below the floor" if the chain
collapses *all the way*; bound the span and the cluster closes at the cap, and
the means it emits can land closer together than the floor. Minimal shape:

```
lines  0.000, 0.001, … 0.030, 0.031     (tol = floor = 0.03)
merged 0.015, 0.031                     → gap 0.016, under the floor
```

The two passes want opposite things:

* `merge_close_lines` promises **no line moves further than the tolerance**.
  Bounding the chain is what makes that true.
* the floor promises **no surviving gap is below the floor**. Only an unbounded
  chain delivers that.

You cannot have both from one primitive. **The floor keeps the unbounded
chain**, now passed explicitly (`max_span_mm=float("inf")`) at the one call
site where the bound is wrong, rather than inherited from a default that was
wrong everywhere else.

### The thinning primitive, and why it is not here

The first attempt was a new primitive — `enforce_min_gap`, which *thins*
instead of averaging: sweep in order, emit a line only when it clears the last
emitted one by the floor, drop the rest. On paper it satisfies both contracts
at once. Every emitted gap is ≥ the floor, every dropped line has a survivor
within the floor (so displacement is bounded by construction), and survivors
are the caller's own forced lines rather than invented means.

It regressed the SR-288 launch-fidelity gate:

```
FAILED tests/test_openems_region.py::test_solar_pad_ports_s21_phase_delay_matches_eps_eff
  assert health["parsed"] and health["healthy"] is not False
  {'dropped_primitives': ['metal_GND (LinPoly)', …], 'excitation_covered': False, …}
```

23 passed, 1 failed against 24 passed on `main` — same box, same venv, same
test, so not a flake and not the venv.

The mechanism is the difference the paper argument misses: **thinning keeps the
FIRST member of a run, averaging keeps its MEAN.** For a cluster spanning
[0, 0.029] that is 0.0 rather than 0.0145 — outside a thin polygon there rather
than inside it. openEMS then has no mesh line inside that polygon and drops the
metal primitive, which is what `dropped_primitives` is reporting, and the solve
stopped covering its own excitation. Averaging keeping a representative in the
*middle* of every feature is load-bearing, not incidental.

Worth noting what did *not* find this: the plan and the grid built from it are
byte-identical between the two trees (0.2 mm resolution, 0.03 floor, 1 746 360
cells, 210/154/54 lines). The divergence only appears in the mesh
`simulate_net` builds after adding perimeter stitch barrels — denser forced
input than the planner alone ever sees. A planner-level A/B says "no change"
here and means it.

So thinning is not shipped. There is no caller for it, its failure mode is
worse than what it replaces, and unused API is how `export.py` accumulated four
overlapping clearance reconstructions. What remains is a regression test
pinning the floor's unbounded requirement, so the next reader does not repeat
the reasoning and re-break it.

**This bounds SR-794's claim honestly: it fixes the sliver merge, not every
merge.** The floor still carries unbounded displacement — but at a tolerance
the caller chose and passed, stated at the call site instead of inherited, and
watched by the collapse guard below.

## 4. The floor guard (SR-794 item 5)

`build_general_mesh` now reports in its summary when a merge keeps ≤ 5 % of a
line set of ≥ 500 lines (`merge_collapse_warnings`, forwarded onto the plan's
`warnings`). Sized off the failure it exists to catch — 107 943 forced fill
lines collapsing to 23, i.e. 0.02 % — with enough headroom that the densest
real straddle set measured here (~2 000 of ~3 800 merged away, 47 % kept) never
trips it.

With the span bound on, this should never fire. That is the point: it reports,
it does not veto, and if it ever speaks it is a defect report.

## 5. What was verified, and how

**25 of 27 fixture meshes are bit-identical; two gain exactly one line.** The
nine validated fixtures — `microstrip_50ohm`, `plane_pair`,
`coupled_lines_diff`, `return_path_solid/slot/bridged`, `via_transition`,
`via_fence`, `stub_notch` — exported and meshed at λ/50 for
f_max ∈ {4, 5, 10} GHz, compared by SHA-256 over the full x/y/z line arrays
against `main`:

| fixture | main | with the bound |
|---|---|---|
| `return_path_bridged` @ 4 GHz | 109 / 66 / 8 | **110** / 66 / 8 |
| `via_transition` @ 5 GHz | 89 / 68 / 26 | **90** / 68 / 26 |

One extra x-line each, where an unbounded chain had reached across two clusters.
Both fixtures' solver tests pass.

⚠ This **corrects the SR-712 slice-2 doc**, which recorded all nine as
bit-identical. That check was run at those fixtures' own simulation knobs; this
one sweeps three frequencies each, and at two of the 27 combinations the mesh
does move. "Bit-identical" was true of what was measured, not of the fixtures.

⚠ And a note on how this nearly went wrong. The first version of this check
reported 27/27 identical. It was run as `python /path/to/probe.py`, which puts
the **script's** directory on `sys.path[0]` — so `import kicad_mcp` resolved
through the shared dev venv's editable install to `~/SilkRoute`, a
third checkout on an unrelated branch. Both arms measured the same stale tree,
which is exactly why they agreed. Heredoc (`python - <<EOF`) and `pytest` both
resolve the cwd and are safe; a script file in a scratchpad is not. See
`feedback_file_scripts_hit_sibling_checkout`.

Region plans, main against this branch (all fitting):

| plan | main | this branch |
|---|---|---|
| plain (`f_max=5 GHz`) | 142 576 cells, no floor, 67/76/28 | 2 469 852, no floor, 363/243/28 |
| `resolve_traces` + `draw_pads` | 3 560 436, no floor, 333/198/54 | 392 472, floor res/6, 92/79/54 |
| + `corridor_net` + `ref_layer` | 1 746 360, floor 0.03, 210/154/54 | 1 088 370, floor 0.03, 145/139/54 |

The plain plan's 2.47 M against its old `< 1_000_000` is the honest cost of the
fix: that threshold was measuring the collapse, not the region. The region had
been under-resolved and the budget was being met by averaging away the forced
lines that would have shown it.

**But the other two plans come out COARSER than main, and that needs saying.**
Bounding the sliver merge makes it keep more lines, which hands the floor merge
a *denser* input; its (necessarily unbounded) chains then run longer and
collapse harder. Removing a silent collapse in the first pass feeds a worse one
in the second. The `base` plan additionally escalates a floor it did not need
before, because without one it now reads 22.9 M against a 12 M budget.

Both still pass their physics gates, including the launch-fidelity test on the
corridor plan — so this ships, but SR-794 has not made every mesh more faithful.
It has made the *sliver* pass honest and left the floor pass as the place where
resolution is still being traded away silently.

**Filed as SR-872**, with the measurements above, the thinning post-mortem, and
the three properties a replacement has to satisfy simultaneously (gap ≥ floor,
bounded displacement, *and* a surviving line inside every metal feature — the
unwritten one). It blocks SR-712's exporter half for the same reason SR-794 did:
fill geometry is dense line input by definition, so it reaches the floor pass
at its worst. The collapse guard is already pointed at the spot.

## 6. Carried forward

* **A guarantee can depend on a bug.** The CFL floor worked *because* the chain
  was unbounded. Fixing the chain silently removed a floor two call-sites away
  — and it was a test rebuilding the grid and measuring it, not a unit test of
  either function, that caught it.
* **"Satisfies both contracts" is not "does the same job".** Thinning met the
  floor's stated guarantee and the bound's stated guarantee simultaneously, and
  was still wrong, because the real requirement was never written down: keep a
  line *inside* every feature. Two correct-looking invariants did not add up to
  the behaviour the solver depended on.
* **A script file in a scratchpad measures the wrong checkout.** `python
  /tmp/…/probe.py` resolved `kicad_mcp` to a third checkout on an unrelated
  branch, so an A/B across two worktrees compared that tree to itself and
  reported "identical" four separate times. Print `module.__file__` in any
  cross-tree probe; use a heredoc, not a file.
* **Fixing one pass can make the next one worse.** The bounded sliver merge
  hands the floor merge denser input, so the floor collapses *harder* and two
  region plans came out coarser than before the fix. A local invariant improved
  and the end-to-end mesh got worse; only the whole-pipeline numbers showed it.
* **Check whether a ladder has rungs.** Fifteen attempts logged, three distinct
  meshes tried. The attempt log looked like diligence and was mostly repetition;
  nothing in it said so until the resolutions were put side by side.
* **An issue's own blast radius is a hypothesis.** Both region failures were
  real, and both were attributed to the wrong test. Re-measure before fixing.
