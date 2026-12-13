# Phase 4 — Suite D: placement / trace-length optimization corpus

Status: SCOPE (drafted 2026-05-17). Builds on
`phase_4_toy_test_fixtures_scope.md` (Suites A/B/C, shipped 2026-05-16).

## The problem

Phase 4e shipped `cluster_optimizer.py` — a within-cluster, single-ref
hill-climb that minimizes the lex tuple `(hard_violations, soft_violations,
total_l_route_length)`. Defaults are `search_radius=3 grids, max_iters=6,
cluster_margin_mm=5.0`. The kwarg landed but was never exercised by a
fixture corpus designed to stress it: today no test ASSERTS that the
optimizer moves a part it should move, or that wire length drops after
optimization fires.

Two consequences:

1. **Regressions are invisible.** Tightening the optimizer's score
   function (e.g. weighting label crowding higher) could silently kill
   its ability to find the obvious placements without any test failing.
2. **Feature gaps aren't documented.** The optimizer's single-ref
   strict-improvement design has known limits — it can't escape
   two-ref local minima, can't cross cluster boundaries, can't move
   parts further than `search_radius` grids per pass. Without
   fixtures, those gaps live in code comments instead of executable
   regressions.

## The audit pattern

Same end-to-end shape as Suites A/B/C, with one new metric:

```python
def test_<concern>_<fixture_name>():
    spec = load_spec("tests/datasets/placement_optimization/<fixture>.spec.json")
    sch_path, pool = build_and_pool(
        spec_path, ..., use_trace_optimizer=True,
    )
    # 1. ERC clean (topology bar — Suite-C-followup pattern).
    assert count_hard_erc_violations(sch_path) == []
    # 2. No body × wire interior crossings (Suite A keystone).
    overlaps = count_overlaps_by_pair(pool)
    assert overlaps[(Kind.BODY, Kind.WIRE_SEGMENT)] == 0
    # 3. NEW: total wire length under the documented ceiling.
    total_mm = measure_total_wire_length_mm(pool)
    assert total_mm <= EXPECTED_CEILING_MM
```

The third assertion is what makes this Suite D and not "Suite A with
more fixtures." `EXPECTED_CEILING_MM` per fixture is set just above
the optimizer's current best so a regression that makes the optimizer
less effective trips it, while small noise from PWR_FLAG / annotation
movements doesn't.

## Harness changes

- **`build_project` gains `use_trace_optimizer: bool = False`** —
  forwarded to `build_sch`. Default-off preserves all existing
  byte-canaries; Suite D opts in via `build_and_pool`.
- **`build_and_pool` gains `use_trace_optimizer: bool = True`** for
  Suite D fixtures specifically. Suites A/B/C keep their current
  default (False).
- **`pool_audit.measure_total_wire_length_mm(pool)`** — sums every
  `WIRE_SEGMENT` obstacle's segment length. Same wire-bbox →
  endpoints recovery used by `count_wire_through_power_symbol_bodies`.

## Fixture corpus

Under `kicad_mcp/tests/datasets/placement_optimization/`:

### D1 — `crowded_three_chips_tight`

3 SOIC-8 chips, all in the default cluster, initially placed in a
line at non-optimal spacing. Net topology: a star with one chip
(U2) sitting between U1 and U3 but with both nets going U1↔U3 (so
straight U1↔U3 wires would have to detour around U2). Optimizer
should pull U2 out of the line.

- **Optimizer behaviour expected:** moves U2 by ≥1 grid in the
  perpendicular direction.
- **Metric:** `total_wire_length_mm` drops ≥20% vs the un-optimized
  initial layout. Test asserts post-optimize length ≤ documented
  ceiling.

### D2 — `wide_signal_bus_4to4`

Two 8-pin connectors facing each other; 4 nets connecting pin pairs
(1-1, 2-2, 3-3, 4-4). The optimizer should align the two parts'
y-coords so the 4 bus wires emerge as parallel horizontal lines.
Initial layout offsets the right connector by 2 grids in y so the
optimizer must pull it back into alignment for the bus to be clean.

- **Optimizer behaviour expected:** moves J2 in y by ±2 grids.
- **Metric:** `total_wire_length_mm` drops ≥10%. Secondary check:
  the four bus wires share at most 2 distinct H-leg y-coords (clean
  band vs tangle).

### D3 — `decoupler_pulls_to_chip`

One SOIC-8 chip + one 0402 decoupling cap. Spec places the cap 8
grids away from the chip's VCC pin; optimizer should drag the cap
adjacent (within 2 grids) of the source pin.

- **Optimizer behaviour expected:** moves C1 toward U1.
- **Metric:** post-optimize distance from C1 anchor to U1.VCC pin
  ≤ 5.08 mm (2 grids). Wire length drops correspondingly.

### D4 — `branching_signal`

1-source-to-4-consumer signal where the Steiner-tree optimum places
the source at the centroid of the consumers. Spec places the source
at one corner. Optimizer should pull the source toward the centroid.

- **Optimizer behaviour expected:** moves the source part by ≥2
  grids toward the centroid.
- **Metric:** `total_wire_length_mm` ≤ documented ceiling. (Greedy
  MST-lite chain in the optimizer may not find true Steiner
  optimum — accept whatever the optimizer finds and lock it as a
  ceiling.)

### D5 — `mst_local_minimum` (DEFERRED — research-grade)

Originally scoped as an xfail demonstrating that the single-ref
strict-improvement hill-climb can't escape true local minima.
Implementation attempt landed on a 2x2 crossed-wires layout, but
the optimizer's lex score `(hard, soft, length)` accepts moves
that WORSEN length while improving hard/soft, and that flexibility
let it escape the attempted local minimum (wire 216 → 74 mm). To
engineer a true single-ref-trapped minimum we'd need a fixture
whose initial state has 0 hard / 0 soft (so only length is at
play) AND a body geometry that forces every single-ref length-
improving move to body-collide. Deferred — write D5 once a
specific local-min motivating bug surfaces in solar_charger or a
real design.

## Implementation order

1. Scope + harness wiring (`use_trace_optimizer` plumbing, new metric
   helper) — one commit.
2. D1 + D2 in one commit (the two "moves should clearly happen" cases).
3. D3 in its own commit (decoupler-to-chip — checks a documented Phase
   4e heuristic).
4. D4 (branching) in its own commit.
5. D5 in its own commit, with the xfail reason calling out the
   architectural gap.

Each fixture's `.spec.json` carries a `_comment` field documenting:
- The "bad" initial placement (with coords).
- The expected optimizer move (which ref, which direction, how far).
- The expected post-optimize wire-length ceiling.

## Conventions

- Spec format: identical to Suites A/B/C. No new fields required.
- All parts share the default cluster (omit `subsystem`) so the
  optimizer treats them as one search space.
- `honor_spec_positions=True` (the existing default for toy fixtures)
  — the placer doesn't get a turn before the optimizer.
- Each fixture's test asserts ERC clean + `BODY × WIRE_SEGMENT == 0`
  in addition to the wire-length ceiling, so the optimizer's
  improvements can't come at the cost of breaking topology.

## Out of scope

- **Multi-cluster optimization.** The optimizer doesn't move parts
  between clusters today; Suite D fixtures all live in the default
  cluster.
- **Pixel-level wire-routing aesthetics.** The current `_l_route`
  heuristic produces L-shapes; whether the optimizer prefers
  ┐-shape vs └-shape is not metered.
- **Solar_charger scale.** Suite D fixtures are 3-8 parts; the
  optimizer's O(N² + L²) inner loop is still ~seconds even on
  solar_charger's 115 parts, but cross-cluster swaps and SA-based
  escape are research-grade and intentionally not covered here.
- **Optimizer parameter sweeps.** `search_radius` / `max_iters`
  defaults are validated implicitly via Suite D passing; explicit
  parameter-sweep regression tests are a separate concern.

## Findings — all four D fixtures PASS strict assertions on SOIC chips

The Suite D corpus runs against the original multi-pin SOIC-style
fixtures (Conn_01x08 / SOIC-8 stand-in), NOT the 2-pin Device:R /
Device:C oversimplification that earlier sessions had tried. The
closing fix was at the sch_writer post-emit body-cross check, not
at the fixture level.

**Strict assertions** (all five enforced — none "advisory"):
- (a) optimized wire length < baseline × per-fixture ratio
- (b) ERC clean
- (c) optimized wire length ≤ absolute ceiling
- (d) `BODY × WIRE_SEGMENT == 0` — no wires-through-bodies
- (e) `count_wire_interior_through_pin_tips == 0` — no wires that
  silently bond to a foreign pin via KiCad's connect-by-coord rule

D2's ratio is 2.0 (vs 0.80-0.85 for the others) because its baseline
drops 3 of 4 bus nets to per-pin labels — wires those nets contribute
0 mm to baseline. When the optimizer fixes the placement so all 4
draw cleanly, total mm goes UP even though the visual quality
(drawn bus > scattered labels) clearly improved. The length-only
metric can't see this; the absolute ceiling enforces "not runaway."

### The optimizer-vs-emitter gap and how it was closed

The gap is real and stems from these facts:

1. The optimizer's score function uses 2 L-route variants (elbow at
   `(b.x, a.y)` and `(a.x, b.y)`); the emitter's variant set has 5
   baseline polylines (straight, L×2, Z×2) plus U-detour, Z-detour,
   and A* fallbacks.
2. The emitter applies `_trim_body_for_pin` to endpoint refs to
   permit pin-tip terminations while still rejecting wires that
   re-enter the body interior; the optimizer's score uses
   un-trimmed full bodies and a no-endpoint-skip strict-inequality
   check.
3. Pin geometry: `Conn_01x08` puts pin 1 on the LEFT side of the
   body; a horizontal wire from pin 1 to a part on the right has
   to wrap around the body. Whether that wrap goes ABOVE or BELOW
   depends on the variant choice.

Earlier sessions tried two failed closings:
- Make `BODY × WIRE_SEGMENT` "advisory" — masked the bug, user
  caught it on render review.
- Oversimplify fixtures to 2-pin Device:R / Device:C — user
  correctly called this cheating ("the toy problem is being
  changed, not solved").

This session's closing path:
- **Recompute `sheet_body_bboxes` after the optimizer moves
  parts** (sch_writer.py:1382-1405). Previously the bbox map was
  built once at line 1096, BEFORE the optimizer ran. The
  downstream post-emit body-cross check at line 1554 was then
  comparing OPTIMIZED wires against SPEC-position bodies and
  missing the real violations.
- **Tighten the post-emit `extra_failed` loop** (sch_writer.py:
  ~1554). Drop the `allowed_refs` endpoint-exemption: any wire
  crossing any body bbox (no matter whose net) is a real violation,
  not a legitimate "wire touches its own endpoint." Pin tips sit
  OUTSIDE body bbox under sensible symbol library conventions; the
  strict-inequality + 0.01 mm margin in `segment_crosses_bbox`
  preserves the legitimate-termination case while catching loops
  through any body interior. Nets that fail this stricter check
  fall through to the same per-pin-label fallback that
  `failed_drawn_nets` already uses.

With these two changes, the optimizer can still SCORE a layout as
clean while the emitter then routes a wire through a body — but
that wire gets demoted to labels at post-emit, so the rendered
schematic shows either a clean drawn wire or per-pin labels.
Either is visually correct; the user's bar is "no wires through
bodies."

### Concurrent fix: `_ScoreState` ↔ `_evaluate` divergence

The previous session's "both-elbow variant" partial fix in
`cluster_optimizer.py` introduced a drift:
- `_compute_net_trace_with` scored variants by `(v_hard, v_len)`;
  `_evaluate` used `(v_hard, v_soft, v_len)`. They could pick
  different winners for the same chain edge when v_soft differed.
- `_delta`'s step 6 (nets-not-containing-X) froze cached variants
  instead of re-picking under X's new body position. X is a
  non-endpoint obstacle for those nets' chain edges; when X moves,
  the variant choice may shift.

Both fixed in this session:
- Variant scoring uses `(v_hard, v_soft, v_len)` consistently.
- `_delta` / `commit_move` always recompute caches for nets-without-X
  under the candidate world. Per-move cost O(N) instead of O(1),
  but bounded — `test_score_state_matches_full_evaluate_after_random_commits`
  now passes 10/10 seeds.

A bbox-overlap "skip-when-X-is-irrelevant" shortcut was tried but
accumulated drift across move sequences (cached segs flip via
intermediate re-picks; later moves' relevance checks can't reason
about that history). Always re-picking is the safer contract.

### D5 — still deferred (research-grade)

Originally scoped as an xfail proving the strict-improvement hill-
climb can't escape a true local minimum. The 2×2 crossed-wires
attempt didn't trip the optimizer — its lex score
`(hard, soft, length)` accepts length-worsening moves that improve
hard/soft, which let it escape (216 → 74 mm). Engineering a true
single-ref-trapped minimum needs a fixture whose initial state has
0 hard / 0 soft (so only length is at play) AND a body geometry
that forces every length-improving single-ref move to body-collide.
Defer until a real motivating bug surfaces.

## What this surfaces

After Suite D lands, the next session knows precisely:
- Which placements the Phase 4e optimizer DOES find (D1-D4).
- Which one it CAN'T find without a feature change (D5).
- Whether a future change to the score function broke any of the
  above (regression tests).

This closes the gap from `phase_4e_trace_optimizer_kickoff.md` between
"the optimizer ships" and "the optimizer's contract is asserted."
