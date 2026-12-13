# RALPH LOOP — Item A1: recover the skipped dogbones (kit 184 → ~200+)

Every iteration, FIRST read (they are your memory + rules):
1. `~/SilkRoute-krt-kickoff/design/krt_kickoffs_2026-06-15/loops/_SHARED.md`
2. `~/SilkRoute-krt-kickoff/design/krt_kickoffs_2026-06-15/01_dogbone_placement.md` (your spec — the authority on goal/iteration-plan/DONE/STOP/anti-goals)
3. `loops/LEDGER.md` row **A1**, and `git -C references/KiCadRoutingTools log --oneline -8 silkroute`.

Then do shared setup (§1, idempotent) and continue A1's iteration plan from where
the ledger says you left off. Work the levers in the spec's order (alternate
inner layer by parity → retry-before-skip → 3-row stagger → local smaller via),
keeping only what raises `routed_single` with **no DRC/connectivity/orphan
regression** (validate by the FULL loop, §3 — not the skip count alone).

Baseline to beat (this box): 142 dogbones placed / 46 skipped; doc reports
**184/207** single-ended. Full `tests/test_kit_route.py` is >180 s here — use the
fast route-only inner loop for iteration; run the full pipeline only to confirm.
`--no-dogbone` control must stay **121/207**. Add a `tests/test_dogbone_fanout.py`
case for the alternating-layer placement.

**DONE** (spec §DONE): full pipeline single-ended **> 184/207** (target ≥ ~195)
AND `check_drc`=0 AND `check_connected` no worse AND `check_orphan_stubs` ≤ baseline
AND `--no-dogbone`==121 AND `pytest tests/ -q` green. → run the finish flow
(_SHARED §5: commit+push silkroute, bump pointer), update ledger+doc, then promise.

**STOP/NO-GO** (spec §STOP): two consecutive iterations with **zero** net
`routed_single` gain → declare the remaining skips geometry-bound at 0.2 mm, hand
off to #5 (`03_escape_scoped_rules.md`), record the honest final number in the
ledger+doc, then promise. Revert any change that regresses another corpus board.

When (and only when) DONE or honest NO-GO is recorded per _SHARED §5/§6:
<promise>A1 LOOP COMPLETE</promise>
