# sch_gd size-gated DEFAULT lever selector (R8 ship) — 2026-06-01

**Shipped.** A bare `run_on_spec(spec)` on a SMALL design (≤ `_AUTO_LEVER_MAX_PARTS`
= 30 parts) now auto-selects the best placement-lever combo. This is Task 1 of the
2026-06-01 kickoff (`design/sch_gd_next_session_kickoff_2026-06-01.md`) — the R8
win made default-on. Branch `sch-gd-flow-order` (worktree `~/sch-gd-review`).

## What it does

`glue.run_on_spec` is now a thin wrapper:
- BARE call (`run_on_spec(spec)`, optionally only `diag=`) + small design →
  `_auto_select_levers`: builds each `_AUTO_LEVER_CANDIDATES` combo via `_run_once`,
  scores each on the SERIALIZED production scorer + honest area pool, picks via
  `_pick_best_lever_run`, returns the winner.
- ANY explicit kwarg (a lever like `align_decaps=True` or a mechanism flag like
  `use_plan=`/`legibility_refine=`) → `_run_once`, the single-candidate primitive,
  UNCHANGED. So every mechanism A/B test stays single-candidate and byte-identical.

The old `run_on_spec` body was renamed `_run_once` (the single-candidate primitive).

## The gate (`_pick_best_lever_run`) — and WHY it is what it is

`runs` = `(combo, RunResult, honest_area, serial_lex)` per candidate. Gate:
1. **correctness + monotonicity, on the SERIALIZED score:** keep candidates whose
   serial `(lethal, HARD, SOFT)` ≤ the default `{}` build's. Then
2. **objective:** minimise the HONEST area-weighted cost (serial SOFT/cosmetic break
   ties). Ties favour the earlier candidate (`{}` first → default wins, minimal
   perturbation).

Three failure modes this JOINTLY avoids — each killed a simpler gate:

| simpler gate | what it ships wrong |
|---|---|
| honest-pool lethal/HARD (what `select_best_levers` used) | **crystal_load `align_decaps`**: honest pool says `(0,0,10,3)`, but the serialized artifact is `(0,1,10,3)` — a `critical_attach_far` HARD the honest pool is BLIND to. Would ship a HARD regression. |
| serial count, area-blind | **bq `decap_anchor`** (serial SOFT 11→17): a count-up trade for area. Serial-SOFT≤default rejects it (keeps `joint_power`, SOFT 11, cosmetic 13→10). |
| serial count, count-first (lex-then-area) | **mcu `decap_anchor`** (serial SOFT 13→11 but honest area 7.8→**95.6** — a sprawled "mirage"). The honest-area objective rejects it. |

So: **serialized lex for the gate** (production truth, no blind spots) + **honest area
for the objective** (catches the sprawl mirage). This was found by measurement, not a
priori — see `design/sch_gd_lever_measurement_2026-05-31.md`.

## Per-fixture picks (the corpus, `PYTHONHASHSEED=0`)

| fixture | pick | serial lex | vs default-serial |
|---|---|---|---|
| bq25622 | joint_power_annotation | (0,0,11,10) | cosmetic 13→10 |
| crystal_load | **default** | (0,0,13,5) | align rejected (serial HARD) |
| crystal_rotated | default | (0,0,7,3) | — (old floor was stale) |
| dual_ldo | align_decaps | (0,0,6,7) | SOFT 7→6, cosmetic 9→7 |
| **four_sided** | align+decap | (0,0,7,5) | **SOFT 13→7, honest area 112→54** |
| mcu | default | (0,0,14,4) | mirage rejected (old floor stale) |
| opamp | decap_anchor | (0,0,6,2) | SOFT 8→6, cosmetic 3→2 |
| signal_bus | default | (0,0,12,4) | — (old floor stale) |

Every fixture: serial lethal/HARD stay (0,0); serial SOFT/cosmetic only HOLD or DROP
vs the default build. 4 fixtures change geometry (bq, dual_ldo, four_sided, opamp);
the other 4 keep the default (crystal_rotated/mcu/signal_bus floors were just stale).

## Cost

One `_run_once` + one serialize+score per candidate. Curated `_AUTO_LEVER_CANDIDATES`
(5: `{}`, `decap_anchor`, `align_decaps`, `decap_anchor+align_decaps`,
`joint_power_annotation`) bounds this vs `select_best_levers`' exhaustive 7. Gated to
≤30 parts; large boards (solar = 115 parts) never reach this glue at all
(`build_project` uses `pcb_writer`, not sch_gd). Scorecard module went 8 fixtures ×
~5 builds ≈ +4 min.

## Rebaseline

- `_GD_FLOOR` (test_sch_gd_scorecard) updated to the SELECTED serialized lex. Only the
  report-only soft/cosmetic slots moved; lethal/HARD stayed (0,0) → the Tier-1 ratchet
  assert never tripped. Several old soft/cosmetic floors were stale and were refreshed.
- `test_select_best_levers_never_regresses` now compares against `_run_once` (the
  plain default), not the auto-selecting `run_on_spec`.
- `select_best_levers` unified onto the shared serial-gated `_pick_best_lever_run`.

## Gotchas hit (for the next session)

- **`Path` is NOT imported in glue.py.** `_serialized_lex` first used module-level
  `Path` → `NameError` swallowed by its `except` → every candidate scored `None` →
  selector silently fell back to default on EVERYTHING (the wins vanished). Fixed with
  a local `from pathlib import Path as _Path`. Lesson: a swallowing `except` in a
  selector hides a total no-op; smoke-test that a KNOWN win actually fires.
- **Honest pool ≠ serialized score on lethal/HARD.** The honest pool
  (`build_pool_from_geometry`) misses `critical_attach_far`. Never gate correctness on
  it; the serialized production score is the only complete signal.
- **opamp/bq nondeterminism** (id()-ordered placer): the COMBO pick is stable across
  hash seeds (verified 3×), but the serialized soft/cosmetic of the picked combo can
  drift run-to-run. The scorecard only hard-asserts lethal/HARD (stable); soft/cosmetic
  in `_GD_FLOOR` is one representative serialization (report-only).
- Ordering inside the selector: serialize FIRST (pristine geometry), then
  `_honest_lex_area` (which snapshots/restores). The returned winner has been
  serialized once (power-symbol relocation applied) — downstream re-serialize is
  idempotent, same as `select_best_levers` already relied on.

## Follow-ups (NOT done)

- The selector is corpus-validated but the cost (5× build+serialize per small default
  build) is a real latency hit on the interactive MCP path. If that matters, a
  cheaper pre-filter (honest area to shortlist, serialize only the shortlist) is
  possible — left out for simplicity/correctness.
- Tasks 2 (new multi-block R12 fixture) and 3 (placement-bound R6/R10/R13) from the
  kickoff remain.
