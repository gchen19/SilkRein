# Phase-0 verification-foundation — review & additions (2026-06-09)

Companion/addendum to `sch_gd_phase0_verification_foundation_handoff_2026-06-09.md`. The
handoff's core moves are right — **0a determinism-first** (byte-golden on a non-deterministic
emit is a non-starter) and **0c netlist-equivalence** (the only test that answers "did the
refactor break a connection"). This doc adds suggestions, corrects two conflations, prunes
tests that aren't pulling their weight, and sets expectations.

## Independent re-verification (what I could and couldn't reproduce)

Ran the handoff's own repro on `main` (manual deps + a reconstructed symbol lib):

- **`opamp_inverter`: byte-identical across two random-seed processes — UUIDs included** (0
  diff lines), using the full `serialize(center_on_page=True, relocate_crossing_stubs=True)`
  path. The handoff's table lists opamp as "DIFFERS (4 lines)." It did **not** reproduce here.
- **`mcu_quad_decoupling` / `four_sided_chip`: could not run** — the selector (candidate combos
  × O(N²) `_run_once`) exceeds the sandbox's 45 s ceiling on a 16–32-pin part, so I can neither
  confirm nor refute their 22/24-line diffs.

Two things follow. First, **UUIDs are cross-process deterministic** (at least for opamp), which
softens the handoff's "strip UUIDs because they're seed-noisy" rationale — see corrections.
Second, the nondeterminism is **topology-specific** (triggered by something the multi-side decap
fixtures have and opamp doesn't — consistent with the handoff's "suspect `_pwr_*` / router
per-net order"). **Action: re-measure the exact table on `main` with the exact args before
trusting it** — at least one cell didn't hold, and the whole of 0a is scoped from that table.

## The one question 0a must answer first: *reorder* or *extra segments?*

The handoff says the diffs are "`(wire ...)` blocks (reordered / extra segments)" and then offers
fix #3 — "sort `geometry.wires` at the end of serialize" — as a valid (if last-resort) fix. **These
are two different bugs and fix #3 only addresses one of them:**

- **Reordered, same wire count** → a pure ordering artifact. Sorting at serialize (or a total
  order at the iteration site) makes runs identical. Benign. Fix #3 is fine.
- **Extra/missing segments, different wire count** → `run_on_spec` is producing a **different
  schematic** across runs (different geometry, possibly different realized connectivity). **Sorting
  cannot fix a count difference** — you can't sort two different-length lists into equality — and,
  more importantly, this is a **latent correctness bug**, not a cosmetic one: a redundant/dropped
  segment that appears only on some runs. Fix #3 would *mask* it.

So **0a's very first step is to bucket the diff: `grep -c '(wire' run0 == run1`?** If counts ever
differ, fix #3 is off the table and the root cause is mandatory (it's the kind of thing that also
trips the same-net-doubled-wire decoy). The handoff should make this the gate on choosing fix
#1/#2 vs #3, not list #3 as a co-equal fallback. (I couldn't run the multi-side fixtures to settle
it; this is the highest-priority unknown.)

## Corrections to the handoff

1. **Don't conflate ordering-determinism with geometry-determinism** (above). Re-frame 0a as "make
   the emitted *geometry* a pure function of the spec," of which wire *order* is the easy half.
2. **UUID handling.** opamp shows UUIDs stable cross-process, so they're already a deterministic
   function of identity, not the seed. Two consequences: (a) stripping them in 0b is still fine
   defensively but isn't load-bearing; (b) **more useful is to assert UUIDs are a `uuid5` of stable
   identity** (ref/net/pin), because edit-preservation (Phase-4b lock) rebuilds *compare* UUIDs —
   "byte-stable rebuild," which the handoff itself lists as a determinism consumer, **requires**
   stable UUIDs, and stripping them in the test *hides* whether that holds. Make UUID-stability a
   0a assertion, not a 0b strip.
3. **0c's fast-loop depends on `kicad-cli`.** `kicad-cli sch export netlist` is the right
   *authoritative* oracle (independent connectivity, not sch_gd marking its own homework), but it's
   a heavy external binary not present in every dev/CI env (it isn't in this sandbox). Don't put it
   in the "<2 min inner loop" as the only netlist check — see the two-tier suggestion below.

## Additional suggestions

- **Replace the 2-process determinism test with an input-order *property* test.** Spawning two
  random-seed subprocesses samples weakly (two draws can miss a low-probability collision order).
  Stronger *and* faster: in one process, **shuffle the spec's `parts`/`nets` order K times, emit,
  assert identical canonical output.** Input-order-independence is the property you actually need
  (it's what guarantees stability across teammates/CI and across spec re-serialization), it's the
  emit-side analogue of the handoff's own (D) order-independence, and it doesn't pay a subprocess
  per sample. Keep one cross-process check as a belt-and-suspenders smoke.
- **Two-tier netlist-equivalence.** Inner loop: an **in-process geometric netlist** computed from
  `geometry.wires + labels + junctions` (union-find on endpoints) → `{net: frozenset(pins)}`,
  kicad-cli-free, milliseconds. Authoritative gate (per-PR, not per-edit): the `kicad-cli sch export
  netlist` cross-check. The in-process one is "did *my* geometry realize the spec"; kicad-cli is the
  independent confirmation. You get the speed without losing the oracle. (Pin the kicad-cli version
  in the harness — netlist semantics drift across KiCad releases.)
- **Negative-control the harnesses themselves.** A safety net that can't go red is worthless. Before
  trusting 0b/0c through five phases, feed each a *deliberately broken* emit — drop a net, swap two
  pins, delete a wire, double a segment — and assert byte-golden / netlist-equiv / lex each **fail**
  on the right one. This is cheap and is the difference between "green" and "green and meaningful."
- **Assert selector determinism, not just emit determinism.** `_AUTO_LEVER_CACHE` / `_spec_key` and
  the candidate iteration must pick the **same lever combo** cross-process/cross-order, or Phase 3's
  (D) order-independence is testing on sand. Add "chosen combo is stable" to 0a (this is also the
  cheap precursor to the (combo) localized golden).
- **Smoke 0a + 0c on solar_charger in Phase 0.** The harnesses are toy-corpus-only; a 115-part board
  can be nondeterministic in ways the toys don't exercise (more `_pwr_*` paths, denser routing). One
  determinism run + one netlist-equiv run on solar_charger as a Phase-0 *smoke* (not a full gate)
  buys cheap insurance against discovering it at Phase 1b. (It may be slow — time-box it.)

## Tests to drop or repurpose

- **Byte-golden on Phase 5 → drop as a gate, keep as a smoke.** Phase 5 (incremental scoring /
  pruning) is a *selector* change; if it picks the same combo, emit is trivially identical, so
  byte-golden adds nothing over invariant **(F) score-equivalence + identical-combo**. The handoff
  already calls Phase 5 output-preserving; let (F) be the gate and demote byte-golden to a smoke.
- **Localized goldens (lever-combo, score-vector) — label them diagnostic, not gates, on
  behavior-changing phases.** On Phase 3 the chosen combo *will* change by design, so a committed
  combo-golden is a diff-review aid, not a pass/fail. Keep them (the "where did it diverge" value is
  real) but don't let a red combo-golden block a Phase-3 PR — that's (C)/(D)'s job.
- **(C) differential parallel-run — bound it and sharpen the assertion.** Keeping cascade +
  registry both live doubles selector runtime; scope it to Phase 3 only and delete the cascade the
  moment the corpus is proven. And the assertion isn't "identical" — the registry is *meant* to beat
  the cascade on `diff_pair`/`regulator`. Make it: **registry lex-dominates-or-equals on every
  fixture, and every strict improvement is a reviewed, intended one.** Strict equality would forbid
  the win you're building.
- **Byte-golden vs netlist+lex overlap — keep byte-golden only where bytes *should* be frozen.** For
  Phase 2 (pure moves) byte-identity is the cheapest strongest check — keep it. For every
  behavior-changing phase, byte-golden degrades to a diff viewer; the real gates there are
  netlist-equiv (0c) + lex-non-regression (B). Say this explicitly so nobody "re-baselines the
  golden" and thinks they've verified anything.

## What to expect from this work

- **0a is the long pole and the real risk.** Best case it's an `id()`-ordered `set` iteration at one
  `_pwr_*`/router site — an afternoon. Worst case the "extra segments" bucket is real and the router
  genuinely produces different geometry across runs — that's a latent correctness bug to root-cause,
  and it's *good* that the foundation forces it into the open now rather than at Phase 1b. Either
  way, **deterministic emit is the single highest-leverage output here**: it's independently required
  by Phase 1 (the determinism fork), edit-preservation (the lock contract is a lie without it), and
  every review diff. Even if the rest slipped, 0a alone pays for itself.
- **0b/0c are mechanical once 0a lands** (a day or two), *provided* kicad-cli is pinned and the
  in-process tier exists.
- **Expect (E) cross-consumer agreement to be RED on day one** (the diff_pair 3-vs-0 lethal
  disagreement) — that's intended; it's the Phase-4 tripwire, written early so it goes green exactly
  when Phase 4 lands. Don't "fix" it in Phase 0.
- **Set the expectation that this foundation guards correctness + stability, NOT taste.** Byte-golden
  + netlist-equiv + lex prove the schematic is *unchanged / connected / not-worse-on-counts*. None of
  them prove it's *legible* — the CLAUDE.md "render it and actually look" step and the VLM arbiter
  remain the only checks on aesthetic regression, and a layout can pass every Phase-0 gate and still
  read worse (the metrics are proxies; that's the standing anti-Goodhart risk). Phase 0 makes the
  refactor *safe*, not *pretty*.
- **Net timeline:** ~1 week, dominated by 0a root-cause; the payoff is a **<2-min inner loop**
  replacing the 26-min scorecard as the iteration gate, which is what makes Phases 2–5 tractable at
  all. Without it the refactor is flying blind — re-baselining goldens with no way to tell a layout
  change from a dropped net.

## One-line bottom line

The handoff is the right foundation; do it before any structural edit. Tighten it by (1) bucketing
0a into reorder-vs-extra-segments and treating a count difference as a correctness bug, (2) making
UUIDs and the selector combo part of the determinism contract, (3) adding a kicad-cli-free in-process
netlist tier + negative controls so the safety net is fast *and* provably able to fail, and (4)
remembering it guards correctness, not taste.
