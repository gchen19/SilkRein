# L2 step-2 verdict — pin-stub rake escape via crossing-trade

**Branch:** `greenfield-sch-motifs`. **Tracking:** issue SR-102. **Builds on:** L2 step-1 (`80171ba4`).
**Supersedes the kickoff** `design/sch_gd_L2_step2_rake_reroute_kickoff_2026-06-29.md` — its root-cause
diagnosis was wrong (see below).

## TL;DR

tps7h4012 (22 `wire_over_pin_stub`) and tps59124 (24) both go to **0 rakes**. Corpus legibility floor
**163 → 122** (−25%), **zero per-tier regressions** across all 33 fixtures, every committed golden
**byte-identical** (golden harness 18 pass / 21 pre-existing missing-golden fails; four_sided_chip passes).

## What the kickoff got wrong (Step 0 findings)

The kickoff's prime suspect — `_repair_floating_pins` — adds **0 rakes** (monkeypatched no-op → still 22).
The real chain, found by bisecting the post-routing actors:

1. **`resolve_wire_crossings` (the wire_hygiene uncross pass) CREATES the rakes.** With `no_wire_hygiene`
   the build has **0** rakes. The uncross pass removes ~1 inter-net wire crossing by rerouting a signal run
   (tps7h4012 net **RT**) *into* U1's dense pin column — raking ~21 stubs. Its `_hyg_rose` guard
   deliberately permits trading a crossing for a rake ("removes a crossing at the cost of a rake … KEPT"),
   and its lex gate scores with `wire_over_pin_stub` **OFF**, so it never sees the 21 LETHAL rakes it just
   created. (Trading 1 LETHAL crossing for ~21 LETHAL rakes is a bad trade the count-blind guard misses.)
2. **The existing `resolve_pin_stub_crossings` (the rake cleanup pass) cannot undo it.** Two reasons:
   (a) its glue gate scores rake-OFF and reverts on any SOFT rise, so a beyond-tip detour (which grazes
   pin text → SOFT↑) is reverted with no credit for the removed rakes; (b) more fundamentally, the engine
   is **crossing-neutral** (`if cand_cross > cur_cross: continue`) — to route RT beyond the tips it must
   RE-ADD the crossing the uncross removed, which the guard forbids. Standalone on the final geometry it
   reroutes **0** runs.

`relocate_crossing_stubs` / `center_on_page` (final-emit serialize transforms) are **not** involved
(relocate OFF = relocate ON = 22). The earlier "1 scorer rake" probe was a frame bug (it scored geom-frame
wires against centered-frame stubs).

## The fix

Two small, scoped changes, both keyed to the step-1 acceptance contract:

1. **`wire_cleanup.resolve_pin_stub_crossings(allow_crossing_trade=False)`** — new opt-in. When True the
   engine minimises a run's **total LETHAL contact** (foreign-stub rakes + wire crossings) instead of
   staying crossing-neutral, so it can run a raked run beyond the tips even when that re-adds one crossing
   (net-lethal win). Still only acts on rake-bearing runs (`cur_stub > 0`); body/foreign-pin/collinear
   cleanliness is never relaxed. Default False → the existing call is byte-identical.
2. **A new last rake actor in `glue` (block `(b)` after the crossing-neutral pass).** It calls the engine
   with `allow_crossing_trade=True` and gates on a NEW `_lex_rake_of` (scores with `wire_over_pin_stub`
   **ON**): **accept iff the faithful rake count strictly drops AND the (lethal, hard, soft) tier tuple
   does not rise**; else revert to the pre-pass snapshot. This is the step-1 contract applied to raw
   geometry.

### Why it is byte-safe

The new block only *keeps* a change when the faithful rake count strictly drops. A board with no reducible
rake (every committed golden, incl. four_sided_chip — all 0 rakes) makes the count un-droppable, so the
gate reverts every candidate and the geometry — and the emitted `.kicad_sch` — is byte-identical. Proven:
golden harness 18/18 committed goldens pass; only the 2 target bucks' counts change in the whole corpus.

### Why the crossing trade is allowed (and reported)

`wire_over_pin_stub` and `inter_net_wire_crossing` are both LETHAL. Clearing a whole raked column for one
re-added crossing lowers the lethal tier (tps7h4012 lethal 23→2: 22 rakes gone, +1 crossing; tps59124
28→6). The per-tier floor (user decision 2026-06-29: net-positive trades allowed) records this as an
improvement, not a regression. tps59124 also trades up 2 HARD (label/power-body, downstream of the moved
wire) — allowed because the lethal drop dominates lexicographically.

## Results (corpus floor, baseline combo)

| fixture     | tier before | tier after | total before→after |
|-------------|-------------|------------|--------------------|
| tps7h4012   | (23, 6, 0)  | (2, 6, 0)  | 29 → 8             |
| tps59124    | (28, 3, 0)  | (6, 5, 0)  | 31 → 11            |
| (other 31)  | unchanged   | unchanged  | —                  |

`tps546c25` (3 residual rakes) is **unchanged** — its rakes are not a single trade-able run; left for a
later pass. Corpus 163 → 122. Zero per-tier regressions.

## Lessons

- **Bisect the actor pipeline before trusting a kickoff's root cause.** The kickoff named the wrong actor;
  a no-op monkeypatch + lever toggles found the real one in three builds.
- **A count-blind hygiene trade is dangerous when the two kinds have very different multiplicities.**
  Trading 1 crossing for 21 rakes "improves a hygiene metric" yet is a big net loss; the cleanup pass that
  was supposed to catch it was itself crossing-neutral and gated rake-OFF.
- **Score-gate raw-geometry passes on the SPECIFIC defect count (faithful), not a proxy or just lex.** The
  internal `_run_stub_crossings` proxy (≈21) tracked the scorer (22) well enough to TARGET, but the ACCEPT
  decision uses the real `wire_over_pin_stub` count so a proxy/scorer mismatch can never churn a golden.
