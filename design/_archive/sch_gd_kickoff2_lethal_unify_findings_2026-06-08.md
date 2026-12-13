# sch_gd kickoff #2 — finish A's lethal promotion + unify the faithful measure (2026-06-08)

**Branch:** `sch-gd-taste-correctness` (worktree `~/sch-gd-integration`).
**Kickoff item:** `sch_gd_authoring_improvements_kickoff_2026-06-08.md` #2 (the recommended
start — "a quick correctness win that de-risks everything"). Pure correctness, no VLM.

## What #2 asked for

(a) Promote `wire_through_body` / `wire_on_body` / different-net crossing into the
production `boundary_score` LETHAL tier (the `_serialized_lex` faithful measure) so the
scorecard catches them. (b) Reconcile the two lethal counters into one faithful function so
`_serialized_lex`, `score_schematic`, and the gap-probe agree (evidence: `_serialized_lex`
scored `diff_pair` lethal=3 while `score_schematic(detect_overlay_short=True)` showed 0; bq
read `(2,0)` phantom overlay-shorts under driven-power-blind serialization vs `(0,0)` faithful).

## Oracle (measured first, `scratch/oracle_lethal_wire_20260608.py`)

Per-fixture `_run_once {}` default pass, scored under BLIND (no `driven_power_nets`) vs FAITH
serialization, with all detect flags. Findings that shaped the design:

- **bq phantom = serialization artifact, confirmed.** BLIND `ovl=2` → FAITH `ovl=0`; `cross=0`
  both. The 2 "lethal" overlay-shorts on bq exist ONLY under driven-power-blind emission.
- **crossing/wtb are serialization-invariant** across the whole corpus (dual_ldo `cross=1`,
  mcu `cross=1` identical BLIND/FAITH). Only the *overlay* family is serialization-sensitive,
  and that path (`_serialized_visual`, scorecard `_overlay/_visual` measures) already uses FAITH.
- The `_run_once {}` default is dirty (overlay/stub/crossing); the **shipped auto-selected
  pick clears them** — the existing green `overlay_short` / `visual_short` ratchets prove the
  shipped corpus is clean. So promoting these to LETHAL adds **0** to lethal on the shipped corpus.

## Design (low-risk; default-off ⇒ legacy byte-identical)

1. **`boundary_score.detect_wire_body_lethal`** (new opt-in flag, default False) threaded
   `score_schematic → score_pool → _classify_pair`. When set, `WIRE_THROUGH_BODY` (HARD→LETHAL)
   and `INTER_NET_WIRE_CROSSING` (SOFT→LETHAL) re-tier. The flag MOVES a violation between
   tiers; it never changes the total count. Every existing caller (legacy `build_sch`, PCB,
   incremental scorer) defaults off → byte-identical.
2. **`_serialized_lex`** (the selector's faithful measure) opts into `detect_wire_body_lethal`
   AND serializes FAITHFULLY (`driven_power_nets`, matching `_serialized_visual` + the shipped
   artifact). The selector's `_pick_best_lever_run` minimises lethal FIRST, so a body-cut /
   crossing is now a lethal the picker will never trade for area. Overlay stays OUT of the
   selector's lex objective (the documented anti-sprawl design) — handled by `_serialized_visual`.
3. **`faithful_lethal_wire_counts(sch_path)`** — one function (in `wire_hygiene.py`, lazy
   scorer import) returning `{wire_through_body, wire_on_body, cross, total, items}`. The
   build-time emit-block (`authoring._scan_lethal_wire_on_body`) and the new scorecard ratchet
   now BOTH key off it → they can't drift. This is the #2(b) unification.
4. **`scorecard` wire_body ratchet** — `_lethal_wire_count` (faithful serialize → unified fn)
   feeds a `wire_body=(wtb,won)` power-stage metric; `test_wire_body_ratchet` pins it at `(0,0)`
   corpus-wide (gold = (0,0), `test_hand_gold_no_wire_body`). Closes the gap the kickoff named:
   the corpus scorecard previously never measured wtb/wob (only the emit-block + scaffold did).
   The crossing third member is already ratcheted by `test_visual_short_ratchet` off the SAME
   `score.all()` crossings, so they can't disagree.

**Why not also re-tier the `_GD_FLOOR` main lex?** The scorecard's `test_..._does_not_regress`
is two-tier: LETHAL+HARD is a strict ratchet-down contract, SOFT+COSMETIC is report-only. The
shipped corpus is `lethal=0, hard=0` everywhere and `wtb/wob/cross=0`, so promotion adds 0 to
the main lex — re-tiering it would be a no-op that risks soft/cosmetic churn from the FAITH
power-symbol obstacles. The dedicated `wire_body` ratchet (mirroring the existing `overlay_short`
/ `visual_short` ratchets) catches the family without disturbing `_GD_FLOOR`.

## Verification

- Oracle: bq phantom reproduced + cleared; crossing/wtb serialization-invariant; promotion
  flag moves crossing/wtb to lethal on the dirty default passes (dual_ldo `(0,0,7,9)→(1,0,6,9)`).
- Fast suite: `test_boundary_score` (+ new promotion unit test), `test_wire_on_body_emit_block`
  (emit-block refactor preserved), `test_hand_gold_no_wire_body` — **79 passed**.
- Auto-select spot-check (shipped path, 3 fixtures): lex tuples EXACTLY match `_GD_FLOOR`
  (crystal_load `(0,0,8,3)`, crystal_rotated `(0,0,6,2)`, dual_ldo `(0,0,6,7)`),
  `wire_body=(0,0)`, `cross=0` — **zero pick perturbation** from the selector change.
- Full gates: scorecard **95 passed (17:51)** — all ratchets incl. new wire_body + _GD_FLOOR
  (no pick perturbation); scaffold **222 passed (43:01)** — detector ratchets / grid-snap /
  determinism byte-identical-green; lever/override **45 passed** (comb, coupled_mirror,
  pin_anchor, port_labels) — no override decision perturbed. Renders clean (dual_ldo, opamp),
  geometry unchanged.

## `test_pool_from_geometry[mcu, opamp]` — 4 failures (investigated)

Two current-code runs (b8eejw07c, bergamhbg) BOTH fail the SAME 4 (`scores_identically` +
`obstacle_multiset_matches` on mcu + opamp) — deterministic, not run-to-run flaky. The test
compares two POOL BUILDERS (`build_pool_from_geometry` vs `build_pool_from_sch∘serialize`) on
ONE `run_on_spec` geometry; my change touches NEITHER builder NOR the test's serialize — only
which combo is picked. The promotion flag CANNOT shift mcu/opamp picks (0 crossing/wtb on their
candidates ⇒ +0 lethal to every candidate). The ONLY change that could shift their pick is the
FAITH-serialization switch in `_serialized_lex` (a proven no-op on `_serialized_lex` COUNTS, but
it changes the candidate file).

**Baseline (`ad9ff94`, pre-change) FAILS the SAME 4 tests** (13:17 run) — opamp diff is a ~1.78mm
label-X discrepancy between the two pool builders on `V_IN`/`PINV` (`build_pool_from_sch` reads
115.06 / 141.73; `build_pool_from_geometry` reads 116.84 / 143.51). **PRE-EXISTING, unrelated to
this change** — a label-bbox builder discrepancy on the densest/nondeterministic fixtures (mcu,
opamp). The taste-correctness integration gate (scorecard 123 + scaffold 222) never ran
`test_pool_from_geometry`, so the branch shipped these 4 red. Left as-is (out of scope for #2; a
separate pool-builder label-anchor fix). FAITH kept (proven harmless + consistent with
`_serialized_visual` / the scorecard / the shipped artifact).

## Files

`boundary_score.py` (flag + 2 tier sites + 2 thread-throughs), `glue.py` (`_serialized_lex`),
`wire_hygiene.py` (`faithful_lethal_wire_counts`), `authoring/__init__.py` (emit-block
single-sourced), `scorecard.py` (`_lethal_wire_count` + `wire_body` metric),
`test_boundary_score.py` + `test_sch_gd_scorecard.py` (ratchet + gold + promotion tests).
