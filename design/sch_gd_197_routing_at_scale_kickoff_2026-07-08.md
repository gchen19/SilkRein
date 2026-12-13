# Next-session kickoff — SR-197 routing / runtime at scale (epic SR-188)

**Status 2026-07-08 (session 2):** SR-195 (placement crash) and SR-196 (unconnected-pad
short) are SHIPPED — PR **SR-199** open to main (`feat/sch-gd-heldout-corpus`). The
remaining generalization lever is **SR-197**. This doc re-scopes it from *measured*
reality, because the previous kickoff's premise was based on a bad measurement.

Read this before touching the router. Everything below is grounded in code + a
fresh `_run_once` measurement, not the earlier grep.

---

## 0. CORRECTION — the "routing collapses to all-labels at scale" thesis was a grep artifact

The 2026-07-08 (session 1) kickoff claimed sonde_u "has ZERO wires — all 42 nets
fell back to labels." **That is false.** It came from `grep -c "(wire "`, which
misses the emitter's `(wire\n\t(pts ...)` format (the token is `(wire` on its own
line, no trailing space). The real numbers from `_run_once(sonde_u).geometry`:

| board | parts | net_render (wire/label/power) | emitted wires | label fell-back (unroutable) | `_run_once` wall |
|---|---|---|---|---|---|
| sonde_u | 25 | 9 / 26 / 2 (+5 template) | **47** | **1** (`/TMS-PROG`) | ~123 s |
| tigard | 92 | 14 / 67 / 4 | **63** | **2** | **9264 s (~2.5 h)** |

At 25 AND 92 parts **routing does not collapse** — 47 and 63 wires draw, with
exactly 1 and 2 unroutable fallbacks respectively. sonde_u is `netlist_ok=True`
after SR-196. The "all labels" picture was never real. (The larger *label* counts —
67 of 85 nets on tigard — are the CLASSIFIER choosing labels up-front for
cross-cluster / single-pin nets, not routing giving up.)

**The catastrophe is runtime: tigard is ~2.5 HOURS for one `_run_once` pass at
92 parts.** That is the SR-197 blocker, full stop — not routing.

**Lesson for the next session:** never count wires with `grep "(wire "`. Use
`run.geometry.wires` (the in-memory truth) or the diag records
(`rule="label_fallback_unroutable"`). A `scratchpad/router_diag.py` that dumps the
table above is the honest instrument — start there.

## 1. What SR-197 actually is (two distinct problems, both real)

Filed as one issue, but they are separable and the **runtime one is the blocker**:

**(A) RUNTIME blowup — the real wall (CONFIRMED).** tigard (92p) takes
**9264 s ≈ 2.5 h** for a single `_run_once`; kit (160p) is worse; interf_u (25p,
120-pin symbol) is minutes-slow. This — not routing — is what makes the solver
unusable on real designs. The hotspot is
`boundary_score.score_pool` — it went O(N²) on dense/large synthesized symbols
(this is the same `boundary_score.py:1282` squared-distance that SR-195 saw
overflow, and the S8 "score_pool O(N²)/30 GB blowup" note in
[[sch_gd_remaining_slices_20260707]]). `score_pool` was *already* grid-indexed
once (`project_sch_gd_scoring_perf_20260616`) — so the task is to find why a
144-pin symbol defeats the index (hundreds of pins/annotations in one cell ⇒
intra-cell pairs are still quadratic) and fix THAT, not re-index from scratch.
Note `_run_once` does NOT run the auto-select sweep (that's `run_on_spec`, capped
at `_AUTO_LEVER_MAX_PARTS=30` anyway) — so the slowness is the single-pass
scorer, confirming it's `score_pool`, not the sweep.

**(B) ROUTING quality at density — measure before you build.** The per-net router
(`layer1_geometry/routing.py`, `BendMinRouter`) is net-local with a **fixed,
tiny candidate set** (`_candidates`): 0-bend (collinear) + 1-bend (HV/VH) +
2-bend detours through exactly the midpoint and `±15 mm` channels off each
endpoint — ~12 shapes. `_is_clear` rejects any that enters an obstacle bbox.
If none clears, the caller (`glue.py ~L1298`) labels the whole net. At 25 parts
only 1 net hits this. **We do not yet know how bad it gets at 92/160 parts** —
that is the first thing to measure (front A gives you those runs for free).

## 2. First tasks (do these, in order)

- **T0 — PROFILE the 2.5 h (do FIRST).** Scale/wire counts are already measured
  (§0) and point squarely at runtime, not routing. What's missing is the
  attribution: **profile one tigard `_run_once`** with `py-spy` (sampling — don't
  wait 2.5 h under cProfile; `py-spy dump --pid <pid>` on a live run, or `py-spy
  record -o prof.svg -- .venv/bin/python scratchpad/router_diag.py`) to confirm
  where the wall goes — `score_pool` vs `refine_for_legibility` vs routing.
  Hypothesis (from SR-195/SR-196): the bulk is `score_pool` (the O(N²) that overflowed
  at `boundary_score.py:1282`). Use a SMALLER slow board (interf_u, 25p, minutes)
  for the profiling loop — same hotspot, 60× faster iteration than tigard.

- **T1 — If runtime dominates (expected): fix `score_pool` at density.** Find the
  intra-cell quadratic on large symbols; bound it (cap comparisons per cell, or a
  finer/adaptive grid, or skip pin-pairs that share an owner symbol). Gate:
  kit `_run_once` wall-time under a few minutes AND `emit_golden_fast` 17/17
  byte-identical (perf-only change). Precedent + grid code:
  `project_sch_gd_scoring_perf_20260616`.

- **T2 — If (and only if) T0 shows real routing fallback at scale: channel-aware
  routing.** Replace the 12 fixed `_candidates` channels with free-channel
  discovery (scan the gaps between obstacle bboxes for an open corridor) or a
  shared wire-graph. The prior scope doc
  `design/sch_gd_channel_aware_rail_router_scope_2026-06-06.md` is RELATED but
  narrower — it co-plans power-rails + glyph-stubs for decap banks (mcu overlay
  shorts), not general density routing. Reuse its obstacle model, not its scope.

- **T3 — Backstop already partly shipped (SR-196).** The netlist-safety invariant
  ("a slid label/stub must not land on a foreign net's wire") is only enforced
  for `unconnected-(...)` pads so far. If T0/T2 surface OTHER foreign-wire bonds,
  generalize it into a pre-emit connectivity-safety check (compare emitted
  partition vs spec partition; retract the offending stub/label).

## 3. Environment + reproduction (cold-start)

- **Branch:** `feat/sch-gd-heldout-corpus` (PR SR-199 open). Worktree with built venv:
  `~/SilkRoute/.claude/worktrees/agent-a55fa591f7e7e80a1`; venv at
  `kicad_mcp/.venv`; **cwd = `<wt>/kicad_mcp`, git root = `<wt>`** (git-add paths
  are cwd-relative: `kicad_mcp/authoring/...`, `tests/...`, docs `../design/...`).
- **Measure a board (build only, ~90 s–min):** `_run_once(spec)` then inspect
  `run.geometry.wires` / `run.diag.records`. NOT `run_on_spec` (auto-select sweep).
  NOT `grep "(wire "`. `scratchpad/router_diag.py` from this session is the template.
- **Full validate (build→erc→netlist→diagnose):**
  `.venv/bin/python scripts/pcb_to_spec.py validate tests/datasets/held_out/<board>/spec.json --entry single`.
- **Byte-identity gate for any scorer/router change:**
  `pytest tests/test_golden_harness.py::test_emit_golden_fast` — 17 pass = green
  (the 21 "failures" are pre-existing missing goldens on this base branch; ignore).
  Also `pytest tests/test_placement_suite.py` and `tests/test_solar_charger_regression.py`.

## 4. DO NOT

- **Do not** trust the old "0 wires / all labels" claim, or `grep "(wire "` for
  wire counts. Measure with `geometry.wires` / diag.
- **Do not** re-attempt the two-tier obstacle-router fallback change in
  `routing.py` — it is inert (the caller labels any non-clear route).
- **Do not** design a global router before T0/profiling proves routing (not
  runtime) is what breaks at scale — the evidence so far points at `score_pool`.
- **Do not** trust `run_on_spec` timing as the per-pass cost (runs the sweep), and
  do not tune a lever or record a golden against the held-out fixtures.

## 5. Pointers

- Issues: **SR-188** (epic), **SR-197** (this), SR-195/SR-196 (SHIPPED, PR SR-199).
- Memory: [[sch_gd_heldout_corpus_20260708]] (scorecard + session-2 detail),
  [[sch_gd_scoring_perf_20260616]] (the grid-index precedent for T1).
- Prior (narrower) router scope: `design/sch_gd_channel_aware_rail_router_scope_2026-06-06.md`.
- Session-1 kickoff (superseded on the routing claim):
  `design/sch_gd_heldout_generalization_kickoff_2026-07-08.md`.
