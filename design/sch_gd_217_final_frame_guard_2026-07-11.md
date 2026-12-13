# SR-217 — wholesale final-frame guard for legibility_refine (2026-07-11)

Branch `fix/217-final-frame-guard` (worktree off `feat/sch-gd-heldout-corpus`
@ `5525e085`). Implements the "SR-183 treatment" issue SR-217 asked for: the
legibility_refine descent's wins don't survive the pipeline at held-out scale
(sonde_u: descent −116 internal → shipped artifact **+25.9 aw_cost WORSE**),
so the whole pass is now guarded on the artifact that actually ships.
Evidence base: `design/sch_gd_197_vlm_proxy_and_s5_2026-07-11.md` §3/§4/§5b.

## Where the guard lives, and why

`_run_once(spec, ..., legibility_refine_guard=True)` (new kwarg, **default
OFF**) dispatches — as its very first statement, before any other local exists,
so `locals()` is exactly the parameter dict and future levers can't drift out
of the passthru — to `_gate_legibility_refine_final_frame(spec, passthru,
diag=)` in `glue.py`, right next to the `_gate_connection_aware_orient`
precedent it copies the shape of.

Why the orchestration layer and not inside the descent:

1. **The comparison is only honest post-downstream.** §5b attribution: the
   post-refine actors (`wire_hygiene` + `glyph_pierce_refine`) trade ~+230
   area-cost for −2 lethal −6 HARD −24 SOFT on sonde_u; any frame scored
   before they run (including the descent's own destack=False frame) is the
   dishonest frame this issue exists to stop trusting.
2. **The downstream actors live inline in `_run_once`'s closure-heavy tail**
   (~1000 lines sharing `ref_bboxes`/`pin_tips`/`routed_hops`/hop-closures).
   Re-running "just the downstream" on a pre-refine snapshot would mean
   extracting that tail — a byte-safety-risky refactor colliding with the
   concurrent SR-197 score_pool work. Instead the guard exploits that
   `_run_once(spec, levers)` is a **pure function of its inputs**: the
   refine-OFF arm re-run IS the artifact that would have shipped.
3. **The SR-183 precedent itself** (`4bef7844`) fixed power_glyph_refine by
   *moving it last* so its per-move gate sees the final frame. legibility_refine
   cannot be moved last — wire_hygiene must run *after* its cap moves to repair
   the routing around them — so the adapted treatment is the wholesale
   two-completed-pipelines comparison.
4. **Per-candidate final-frame scoring is explicitly NOT viable**: it would
   re-add the serialize round-trip ×~800 candidates that SR-197 S3-c removed.
   The guard's whole budget is O(1) extra passes per run.

## Mechanics

1. **ON arm**: one `_run_once` with the caller's levers (guard flag stripped —
   no recursion). If the descent accepted **zero** nudges the arms are
   byte-identical → return immediately; the guard is *free* on no-op boards
   (bq25622). Detection: the `legibility_refine`/`refined` diag record emitted
   only on `n_accepted > 0` (scanned over the records added by this run).
2. **OFF arm** (only when the descent accepted something): one `_run_once`
   with `legibility_refine=False` — the *cheap* arm (no descent in it),
   everything downstream included.
3. **Score both SHIP-frame artifacts** with the honest instruments
   (`_ship_frame_lex_cost`): serialize under `verification.golden.SERIALIZE_KW`
   (the exact final-emit args build_project ships; §5b proved serialize-kw
   variants only wiggle cosmetics) → `build_pool_from_sch` →
   `score_pool(detect_net_merge=True)` → `area_weighted_legibility_cost`.
   Power symbols are snapshot/restored around serialize
   (`_joint_relocate_boxed_ics` mutates sym_at/stub) — the `_honest_lex_area`
   discipline — so the returned RunResult carries pristine geometry.
4. **Decision** — keep the refine pass iff
   `(lethal_on, hard_on) <= (lethal_off, hard_off)` **and**
   `aw_cost_on < aw_cost_off − 1e-6`; otherwise return the OFF-arm RunResult
   (the whole pass reverts). Unscorable ON arm → revert; unscorable OFF arm →
   keep ON; both unscorable → keep ON (today's behavior). The decision is
   recorded as a `legibility_refine_guard` diag record either way.

### Comparison semantics — why NOT plain lex-first-then-cost

The kickoff suggested "lex-first then aw_cost". Measured on sonde_u that rule
would **keep** the regression: the ON artifact is lex-*better*
((4,7,78,64) vs (5,8,78,62) — one of the 5 accepted nudges genuinely clears a
wire-through-C2.2 lethal) yet **+25.9 aw_cost worse** — exactly the shipped
regression SR-217 exists to stop. The rule implemented is instead the refine
pass's **own acceptance contract** ("accept iff cost strictly drops AND
lethal/HARD do not rise; SOFT/COSMETIC may rise — that is the whole point"),
applied wholesale to the final frame — i.e. the same comparator
`refine_for_legibility` and `power_glyph_refine` gate per-move, and the same
shape as `_gate_connection_aware_orient`'s accept (lethal/HARD held + honest
area not worse). Under it sonde_u reverts, mcu/tps61235 keep, esp_prog's flat
(+0.6) trade reverts to the OFF artifact. This is the one deliberate deviation
from the kickoff text, forced by the measured sonde_u numbers.

## Measured results (5-board corpus, `scratchpad/guard_ab_217.py`, one process,
ship-frame artifacts scored with the honest instruments; box load ~3.9)

| board | arm | wall s | artifact lex | artifact aw_cost | guard | byte-check |
|---|---|---|---|---|---|---|
| mcu_decoupling_congestion | OFF | 1.1 | (0,1,12,23) | 80.53 | — | |
| mcu_decoupling_congestion | ON | 13.8 | (0,0,12,17) | 33.79 | — | |
| mcu_decoupling_congestion | GUARDED | 17.4 | (0,0,12,17) | **33.79** | kept | == ON ✓ (win survives) |
| bq25622 | OFF/ON/GUARDED | 1.0/2.9/2.8 | (0,0,12,7) | 24.29 | no-op | all three byte-identical ✓ |
| sonde_u (held-out) | OFF | 5.6 | (5,8,78,62) | 1755.74 | — | |
| sonde_u (held-out) | ON | 23.9 | (4,7,78,64) | 1781.62 | — | |
| sonde_u (held-out) | GUARDED | 27.7 | (5,8,78,62) | **1755.74** | **reverted** | == OFF ✓ (regression stopped) |
| esp_prog (held-out) | OFF | 1.6 | (0,1,52,48) | 689.58 | — | |
| esp_prog (held-out) | ON | 14.0 | (0,1,52,48) | 690.21 | — | |
| esp_prog (held-out) | GUARDED | 19.5 | (0,1,52,48) | **689.58** | reverted | == OFF ✓ (no regression) |
| tps61235 | OFF | 1.4 | (0,0,11,11) | 78.30 | — | |
| tps61235 | ON | 2.8 | (0,0,10,9) | 53.82 | — | |
| tps61235 | GUARDED | 3.7 | (0,0,10,9) | **53.82** | kept | == ON ✓ (win survives) |

Numbers reproduce the SR-217 finding table exactly (OFF/ON columns match
`design/sch_gd_197_vlm_proxy_and_s5_2026-07-11.md` §2 modulo box-load wall
jitter). Every guarded artifact is byte-identical to the arm the guard says it
shipped.

## Wall cost (sonde_u, decomposed)

- ship-frame serialize+score (`_ship_frame_lex_cost`): **0.05 s** per arm
  (×2 = 0.1 s) — the "~2 extra serialize+score passes" budget is negligible.
- OFF-arm pipeline re-run: ~3.7 s warm inside the guard (7.0 s cold standalone;
  the descent-free arm).
- Total guard overhead: 27.7 − 23.9 = **+3.8 s on a 23.9 s refine-ON run
  (+16 %)** — ~0.2× of the descent itself (~18 s), NOT a multiple of it, and
  ~800× cheaper than per-candidate final-frame scoring.

"Both options" per the kickoff, measured/assessed:

1. **OFF-arm re-run (implemented)**: +3.8 s sonde_u, exact by construction.
2. **Compare vs a recorded pre-refine baseline (rejected as unsound)**: would
   cost only +0.05 s, but any pre-refine frame is PRE-hygiene — §5b measured
   that frame ~230 aw_cost below the shipped one (1543.5 vs 1770.4 on
   sonde_u), so the comparison re-opens the exact frame gap the guard exists
   to close (it would revert essentially every board, genuine wins included).
   No sound cheap trigger exists without an OFF-arm artifact.

The no-op short-circuit means boards where the descent accepts nothing
(bq25622) pay **zero** overhead.

## Validation

- **Byte-safety flag-OFF**: `test_golden_harness.py + test_pool_from_geometry.py`
  → all 17 committed emit-goldens + 16 pool-contract tests PASS; the only
  failures are the **21 pre-existing missing-golden fixtures** that
  `.github/ci_deselect.py` already lists (uncommitted corpus baselines — group
  1 of its docstring), byte-for-byte the same F set with the change absent.
- **destack=False validator** (`scratchpad/inmem_score_validate.py`, the S5
  gate): **17/17 OK** (lex/cost/hyg/multiset/segs all identical).
- **Guard-ON corpus A/B**: table above — sonde_u reverted, mcu/tps kept,
  esp_prog reverted-to-flat, bq no-op; byte-identity asserted per board.

## Surprises / notes

- The refine-ON walls measured here (sonde_u 23.9 s vs the kickoff's 70.5 s)
  reflect the S5.x perf work that landed after the VLM session — the guard's
  relative overhead statement holds at either scale.
- The `refined` short-circuit reads the diag records added during the ON run.
  Corner: with `connection_aware_orient=True` + guard, orient's greedy-subset
  trials run with `diag=None`, so a subset-only refine acceptance could in
  principle be missed — the guard then simply short-circuits (ships today's
  behavior); it can never ship something worse than the unguarded pipeline
  did. Not worth plumbing a report channel for until orient+guard are ever
  co-enrolled.
- Enrollment (making any production path actually pass
  `legibility_refine_guard=True`) is deliberately out of scope, mirroring how
  SR-126's lever landed: the flag ships default-OFF and byte-safe; enrollment
  needs its own corpus sweep + gate-train run.
