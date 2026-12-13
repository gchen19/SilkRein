# sch_gd — cleanup & streamline kickoff (2026-06-09)

**Status:** architecture-debt paydown kickoff. Written after the A–E taste/correctness
loop and the `sch_gd_authoring_improvements_kickoff_2026-06-08.md` items #1–#7 landed on
`main` (PR SR-48). Five of seven shipped; #6/#7 are blocked on the
`sch_gd_lane_arbiter_handoff_2026-06-09.md` subsystem. This doc is **not** more features —
it's the structural cleanup that the feature velocity has now made load-bearing.

Audience: the agent taking the engine from "works on the test corpus" to "shippable,
maintainable, and ready for the lane arbiter + real boards."

## Why now (the evidence)

The engine works — scorecard 123 + scaffold 222 green, decoy specificity locked. But the
feature loop added capability without paying structural cost, and three independent signals
say the next feature will cost more than the last:

1. **The cascade wall.** The selector is **8 sequential override stages**
   (`glue.py:5032–5248`: orient → comb → pin_anchor → fb_divider → stat_fanout →
   caption_decrowd → port_labels → coupled_mirror), each mutating a running `chosen`. The
   lane-arbiter handoff records **four failed attempts** to compose #6/#7 within this
   structure and concludes verbatim: *"the arbiter must be ONE coordinated pass, not a
   lever stack … placement ORDER is load-bearing."* The cascade can't express grouped,
   order-sensitive placement. #4 single-sourced the *guard* (`_override_holds`) but left the
   *structure* — and two overrides (comb, orient) still keep bespoke acceptance.
2. **The god-module.** `glue.py` is **5370 lines / 64 top-level symbols**; `_run_once` alone
   is **~1620 lines** (`2621→4241`). The tidy `layer0/1/2/3` directory scaffold is nominal —
   levers, trigger-detectors, scoring, and selection all live in glue. You cannot cleanly
   swap the selector (signal 1) while it's buried here.
3. **Two emit paths.** `build_project`/`build_sch` still default to the legacy MST-pair
   `sch_writer` (`authoring/__init__.py:29`); `engine="sch_gd"` is an **opt-in slice-1** with
   live constraints (`sch_writer.py:1522` — dict-spec only, no `stock_library_root`,
   single-sheet). So users still get the legacy path, and the two have a determinism fork
   (the decoupler-snap `stable_order` split). Every taste/correctness win is one flag away
   from being invisible.

None of this needs a strategy change (S-expr emission + generate-and-score + lex objective
are sound). It's that the implementation outgrew its scaffolding.

## The phases

Ranked so each unblocks the next; **behavior-preserving** phases (0, 2) are proven byte-
identical, **behavior-changing** ones (1, 3, 4, 5) re-baseline the corpus with documented
before/after counts.

| Phase | item | class | preserves output? | unblocks |
|---|---|---|---|---|
| **0** | Refactor harness — byte-golden the corpus emit | safety net | n/a (adds tests) | all of 1–4 |
| **1** | Finish production migration + retire the 2nd path | reach ⭐ | changes (legacy→sch_gd) | users get the engine |
| **2** | Decompose `glue.py` / `_run_once` | debt | **yes** (byte-identical) | 3, 4 |
| **3** | Replace override cascade with a declarative pipeline | architecture ⭐ | changes (re-baseline) | lane arbiter, #6/#7 |
| **4** | Unify the scoring / "lethal" surface | correctness | changes (re-baseline) | 3 (single vector) |
| **5** | Selector scalability for real boards | reach | n/a (perf) | shipping sch_gd default |

**Recommended path:** 0 first (it makes everything else safe). Then 2 and 1a in parallel
(decompose while closing the slice constraints). Then 3+4 as one arc (the declarative
pipeline needs the single scoring vector), with the **lane arbiter as its first citizen** —
proof the new model expresses what the cascade couldn't. 5 validated on solar_charger before
1b flips the default to real designs.

---

## Phase 0 — Refactor harness (do first)

> ⭐ **Execution procedure: `sch_gd_phase0_verification_foundation_handoff_2026-06-09.md`.** It
> expands this phase after a review found a foundational gap: a raw byte-golden **does not work** —
> emission is non-deterministic cross-process (measured: 3/4 corpus fixtures differ; mcu differs even
> under `PYTHONHASHSEED=0` → `id()`-based, so pinning the seed isn't enough), and byte-golden anyway
> only verifies the behavior-PRESERVING phases (0, 2). Phase 0 is therefore three tasks — **0a** make
> emission deterministic, **0b** the (canonical) golden harness, **0c** a netlist-equivalence harness
> (the invariant that verifies the behavior-CHANGING phases 1/3/4, which byte-golden cannot). See the
> handoff for the per-phase verification ladder + the (B–F) invariant toolkit.

**Problem.** Phases 2–4 are large structural edits to a 5370-line module whose only
correctness net is two slow gates (scorecard ~26 min, scaffold ~50 min, OOM in parallel).
You cannot safely refactor at that feedback latency.

**Approach.** Add a fast byte-golden harness: for every corpus spec, snapshot
`run_on_spec(spec) → serialize` output (the `.kicad_sch` text) as a committed golden. A
behavior-preserving refactor (Phase 2) asserts **byte-identical** in seconds, not 26 min.
For behavior-changing phases (1/3/4) the harness prints the unified diff so every output
delta is reviewed, not discovered. Pair with the existing decoy specificity tests.

**Gate.** Harness green on `main` before any structural edit. Effort: low.

---

## Phase 1 — Finish the production migration, retire the legacy path ⭐

**Evidence.** `engine="sch_gd"` exists but is an opt-in first slice; legacy `sch_writer`
is the default and the only path for non-dict specs / multi-sheet / `stock_library_root`.
The two paths diverge on decoupler-snap determinism (the C1 nearest-consumer fix landed on
`build_sch`, gated on `not stable_order`).

**Approach (sliced).**
- **1a — close the slice constraints.** Make `engine="sch_gd"` handle everything legacy
  does: file/dict specs, `stock_library_root`, multi-sheet. (Behavior-changing only where
  legacy was the sole path; corpus-gate each.)
- **1b — flip the default.** `engine="sch_gd"` becomes default in `build_sch` /
  `build_project`; legacy moves behind `engine="legacy"`. Gate: corpus byte-golden +
  **solar_charger** end-to-end (115-part, hierarchical) clean — do **not** flip on toy
  fixtures alone. Preserve the Phase-4b edit-preservation lock contract + the post-emit
  lethal scans.
- **1c — retire legacy placement.** Once nothing calls the MST-pair placer, delete/quarantine
  it. This is what actually kills the determinism fork — one path, one decoupler-snap, one
  determinism mode.

**Gate.** solar_charger emits clean on sch_gd before 1b; legacy unreferenced before 1c.
Effort: high (1b blast radius). ⚠ Depends on Phase 5 (scalability) for the solar_charger gate.

---

## Phase 2 — Decompose `glue.py` / `_run_once` (behavior-preserving)

**Evidence.** 5370 lines, 64 symbols, `_run_once` ~1620 lines. The `layer0/1/2/3` seams
already name the right homes; the bodies just never moved there.

**Approach (pure moves, byte-golden-gated).**
- **Scoring** (`_serialized_lex`, `_honest_lex_area`, `_serialized_visual`,
  `_orient_override_metrics`, `_serialized_caption_overlaps`) → a `sch_gd/scoring.py`
  (the staging ground for Phase 4's consolidation with `boundary_score`).
- **Trigger detectors** (`_coupled_pair_for_mirror`, `_detect_indicator_motif` /
  `_has_indicator_motif`, `_has_fb_divider`, `_dropped_port_nets`, the reverted-clean
  `_detect_gate_drive_motif`) → `layer3_judgment/detectors.py`.
- **Lever bodies** (comb, `_spread_decoupler_caps`, `_fanout_indicator_motif`,
  `_apply_coupled_mirror`, power placement, label horizontalize) → their `layer1/layer2`
  modules.
- **`_run_once` → an explicit ordered pass list.** Since "placement order is load-bearing,"
  make the order **data** — a declared sequence of named passes — not 1620 lines of inline
  control flow. This is the seam Phase 3 plugs into.

**Gate.** Phase-0 byte-golden identical on the whole corpus (this phase changes **no**
output). Effort: medium; high value as the Phase 3/4 enabler.

---

## Phase 3 — Replace the override cascade with a declarative lever/pass pipeline ⭐

**The architectural heart, and the answer to the cascade wall.**

**Evidence.** Eight sequential overrides, each `_build({**combo, lever:True})` then mutate
`chosen`. Order-dependence is the bug generator (the orient×mirror fight; the lane-arbiter's
"groups fight at the shared edge"). Adding a lever = another bespoke stage.

**Approach.**
- **Lever registry.** Each lever = `{trigger, apply, improvement_metric, guard_policy}`.
  The selector evaluates triggers, builds the **curated candidate combos**, and picks the
  **global best under the single lex objective** — order-independent. No more "accept if it
  beats whatever the previous stage left."
- **One acceptance.** Extend `_override_holds` to the two still-bespoke overrides (comb,
  orient) by expressing their improvement as *data* (a metric + direction), not control
  flow. Then acceptance is single-sourced for all levers.
- **Grouped placement passes are first-class.** The cascade can only nudge per-lever; the
  lane arbiter needs to own a **part-set** (`lane_owned`, like `coupled_decaps` /
  `bypass_owned`) placed as a coherent unit that downstream passes respect. The new model
  must support a "coordinated placement pass over a group," computed up front — which is
  *exactly* why the lane arbiter failed inside the old cascade (4 attempts, handoff §2).
- **Land the lane arbiter ON this pipeline** as the proof case (gates #6/#7). If the new
  model can express the lane arbiter cleanly, it's the right model.

**Gate.** Corpus re-baselined with documented before/after; the lane arbiter produces the
`regulator` + `mosfet_gate_drive` golds (xfail → ratchet). Order-independence test: shuffling
lever evaluation order yields identical selection. Effort: high (the linchpin).

---

## Phase 4 — Unify the scoring / "lethal" surface

**Evidence.** ≥3 overlapping scorers — `boundary_score.score_schematic`, `_serialized_lex`,
`_honest_lex_area`, plus `detect_wire_hygiene` / `faithful_lethal_wire_counts` /
`_serialized_visual`. They have disagreed on "lethal" (`_serialized_lex` scored `diff_pair`
lethal=3 while `score_schematic` showed 0). #2 promoted wire-on-body into the production
LETHAL tier but did not collapse the surfaces into one.

**Approach.** One faithful scorer over the **serialized artifact** emitting the canonical
metric vector that the selector (Phase 3), the scorecard, and the build-time emit-block all
consume. Reconcile `_serialized_lex` ≡ `score_schematic` so "lethal" has exactly one
definition; fold the wire-hygiene + visual-short counters in. Pairs with Phase 3 (the
selector's `accept()` needs the single vector).

**Gate.** All three consumers read the same function; corpus re-baselined; gold stays 0.
Effort: medium. No VLM.

---

## Phase 5 — Selector scalability for real boards

**Evidence.** The selector runs the **full pipeline per candidate**, each O(N²)
serialize+score, and the cascade re-builds repeatedly. Fine at 8 levers on toy fixtures
(seconds); on solar_charger (115 parts) the scorecard is already ~26 min and gates OOM in
parallel. There's no incrementality beyond a per-spec memo.

**Approach.** Incremental rescoring (score only the region a lever touched), trigger-gated
candidate pruning (don't build a combo whose triggers can't fire), and a complexity budget
that caps candidate count by design size. Measure selector wall-clock + peak memory on
solar_charger explicitly.

**Gate.** solar_charger selection within a wall-clock/memory budget — a hard prerequisite for
Phase 1b shipping sch_gd as the default to real designs. Effort: medium-high.

---

## Shared discipline (carry forward)

- **Byte-golden before structure.** No Phase 2–4 edit without the Phase 0 harness green;
  behavior-preserving phases prove byte-identical, behavior-changing phases diff-review every
  delta.
- **Anti-Goodhart, lex-monotone, serialized-artifact measurement** — unchanged from the
  feature loop. Re-baseline `_GD_FLOOR` only with documented before/after counts.
- **solar_charger is the reality gate.** Toy fixtures tuned everything; nothing ships to the
  default path until the 115-part board survives it (Phases 1b, 5).
- **Env:** `run_on_spec`; venv `SilkRoute/kicad_mcp/.venv`,
  `PYTHONPATH=<worktree>/kicad_mcp` to override the editable install.

## What NOT to do

- **Don't add the lane arbiter as a 9th bespoke override.** That deepens the wall the handoff
  already hit. Land it on the Phase 3 pipeline as a grouped pass, or wait.
- **Don't refactor `glue.py` without the Phase 0 harness.** A 5370-line module has no other
  safety net at usable latency.
- **Don't flip `engine="sch_gd"` to default on toy-fixture evidence.** solar_charger first
  (Phases 1b + 5).
- **Don't fold the comb's iterative improvement into `_override_holds` as-is** (per #4: it
  risks handing coupled_mirror a lethal-clear exemption that ships the diff_pair tangle) —
  express it as registry data in Phase 3 instead.
- **Don't start a new scorer.** Phase 4 *consolidates*; a fourth measurement surface is the
  opposite of the goal.
