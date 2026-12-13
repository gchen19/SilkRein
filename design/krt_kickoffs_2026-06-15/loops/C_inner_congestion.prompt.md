# RALPH LOOP — Item C: dogbone-placed-but-still-failed nets (inner-layer congestion)

> Smaller/harder residual than A1. **Prerequisite: A1 (and ideally #5) terminal
> first** — they shrink this set. If LEDGER row A1 is not terminal, write "blocked
> on A1" in row C and promise immediately.

Every iteration, FIRST read (your memory + rules):
1. `…/krt_kickoffs_2026-06-15/loops/_SHARED.md`
2. `…/krt_kickoffs_2026-06-15/04_inner_layer_congestion.md` (your spec — authority)
3. `loops/LEDGER.md` rows **A1**, **#5**, **C**; recent `git log`.

Then shared setup (§1) and continue C's bounded plan. Identify the exact failing
set this run (failed_single from the dogbone route JSON_SUMMARY **minus** the
skipped-dogbone nets — the ~4 that escaped to an inner layer but A* couldn't
complete). For each:
1. **Diagnose** with `routing_diagnostics.py` + `blocking_analysis.py` — congestion
   (no free corridor) vs. a rippable local blocker.
2. **Targeted rip-up/reroute** for blocker cases: raise `--max-ripup` *only for
   these nets*, or `rip_up_reroute.py`/`reroute_loop.py` on the named nets. Gate on
   no DRC/connectivity regression.
3. **Layer-bias**: escape these specific pads to the *other* inner layer (In2 vs
   In1) so they don't fight A1's escapes for the same corridor.
4. A genuinely congestion-bound net → record it as the honest floor.

**Anti-goals (proven dead-ends):** doc-02 push-and-shove was REFUTED on kit (rip
whole blocker net → 0/6; gap is pad-pitch-bound, not movable-copper-bound) — do NOT
re-try shove here. Do NOT build the global router in this loop — bounded fixes only.

**DONE** (spec §DONE): full kit `routed_single` up by the recovered count, DRC=0,
conn/orphans not worse, `pytest tests/ -q` green, `--no-dogbone` control still 121.
**STOP (hard budget):** ~6 iterations. Any net resisting targeted rip-up + layer-bias
is **congestion-bound → hand to Tier-3 doc-05A** (`07_standing_backlog.md` T3e);
record which nets and why. → finish flow (_SHARED §5), promise.

When DONE or honest STOP is recorded per _SHARED §5/§6:
<promise>C LOOP COMPLETE</promise>
