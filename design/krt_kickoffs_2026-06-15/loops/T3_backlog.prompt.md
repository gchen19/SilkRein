# RALPH LOOP — Item T3: standing backlog (ONE sub-item per loop run)

> Lowest priority. The spec lists independent sub-items **T3a–T3e**; the rule is
> **one sub-item per loop** — do not bundle. This loop does exactly ONE sub-item
> per launch, then promises; relaunch T3 to do the next.

Every iteration, FIRST read (your memory + rules):
1. `…/krt_kickoffs_2026-06-15/loops/_SHARED.md`
2. `…/krt_kickoffs_2026-06-15/07_standing_backlog.md` (your spec — authority on each sub-item)
3. `loops/LEDGER.md` rows **T3a–T3e**; recent `git log`.

**Pick the target sub-item:** the highest one in this priority order whose ledger
row is still `todo` (skip any already `done`/`no-go`): **T3a → T3b → T3d → T3c**.
- **T3a** doc-04B: 3+-pad stub layer-swaps (multipoint completion; kit 195/208 pads).
  Start: `layer_swap_optimization.py`, `layer_swap_fallback.py`, `mps_layer_swap.py`,
  `stub_layer_switching.py`, `diff_pair_multipoint.py`. DONE: multipoint_pads up,
  DRC=0, conn not worse, tests green. STOP: ~6 iters no gain → NO-GO note.
- **T3b** doc-05B: `tune.py` cost-knob search harness (general tool). DONE: runs,
  emits a ranked table per board, ≥ baseline on corpus. STOP: if no knob beats
  kit baseline (expected per F5 — `--max-ripup 10→30` + `inside_out` were
  byte-identical 121/207), record that, keep it as a tool for *other* boards.
- **T3d** prune → SilkRoute pipeline. **Cheap interim only** (full integration is
  speculative — every real board so far has 0 removable orphans): add
  `prune_orphan_stubs --dry-run` to the `review-routed-board` QA skill; do the
  `cooperative.py` (~L164) hook only if a real board shows removable orphans. If you
  do touch `cooperative.py`, run the solar_charger regression (_SHARED §5).
- **T3c** re-test doc-02 push-and-shove on a genuinely **track**-congested fixture
  (NOT kit — REFUTED there). DONE: a measured verdict on such a fixture. STOP: if no
  suitable fixture exists, note + defer.
- **T3e** doc-04A blind/buried vias: **NOT loopable** — leave as a design item;
  mark its ledger row `deferred (architectural)` and do not start it here.

Do ONLY the chosen sub-item, to its own DONE or STOP/NO-GO, per its hard budget.
Then run the finish flow (_SHARED §5) for that change and update its ledger row.

When the chosen sub-item is DONE or honest NO-GO (recorded per _SHARED §5/§6):
<promise>T3 SUBITEM COMPLETE</promise>
