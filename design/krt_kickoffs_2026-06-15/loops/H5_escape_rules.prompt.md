# RALPH LOOP — Item #5 (H5): escape-scoped design rules (0.15 mm under dense fields)

> Research-grade, hard-budget. **Prerequisite: A1 must be DONE/NO-GO first** — this
> loop only attacks the skips A1 reports as geometry-bound at 0.2 mm. If LEDGER row
> A1 is not yet terminal, write "blocked on A1" in row #5 and promise immediately.

Every iteration, FIRST read (your memory + rules):
1. `…/krt_kickoffs_2026-06-15/loops/_SHARED.md`
2. `…/krt_kickoffs_2026-06-15/03_escape_scoped_rules.md` (your spec — authority)
3. `loops/LEDGER.md` rows **A1** (for its endpoint baseline) and **#5**; recent `git log`.

Then shared setup (§1) and continue #5's plan, smallest-first:
1. **DRC first** (unblocks everything): teach `check_drc.py` a per-region clearance
   from an emitted rule area — prove a hand-placed 0.15 mm escape in-region is
   DRC-clean while the same spacing out-of-region still fails. Unit test it.
   (`obstacle_map.py:36 build_*` already takes a per-NET `net_clearances` dict —
   generalize that to per-REGION. Reuse rule-area parsing: `test_rule_area_keepout.py`.)
2. **Emit the region** in `qfp_dogbone_fanout.py` (rule_area box, clearance 0.15);
   drop the in-region dogbone collision check to 0.15.
3. **Router**: feed the region clearance into `build_obstacle_map` so route.py
   honours it for in-region escapes.
4. Re-run the full kit loop; measure `routed_single` vs. A1's endpoint.

**Anti-goal (critical):** never lower the **global** clearance, and never route at
0.15 without the DRC honouring it (that just hides violations). The emitted board
must open clean in KiCad's own DRC against the same rule.

**DONE** (spec §DONE): full kit `routed_single` **> A1's endpoint** AND `check_drc`
=0 under region-aware rules AND conn/orphans not worse AND every other corpus board
unchanged (no region → 0.2 everywhere); new tests discriminate in/out of region.
**STOP (hard budget):** cap ~8 substantive iterations. If region-aware DRC + emission
nets no `routed_single` gain over A1, **declare NO-GO**, revert, write the honest
floor in the spec+ledger. If step 1 alone is too invasive, ship step 1 (region-aware
DRC + tests) as a standalone enabler and stop. → finish flow (_SHARED §5), promise.

When DONE or honest NO-GO is recorded per _SHARED §5/§6:
<promise>H5 LOOP COMPLETE</promise>
