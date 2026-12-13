# Next-session kickoff — SR-280 close-out: fold `INTER_NET_POWER_SYMBOL_OVERLAP` into `OVERLAY_SHORT_KINDS`

Written 2026-07-19 after the ledger-lens arc closed. This is the **last piece of
SR-280** — the de-stack lever (PR SR-299) and the debt-ledger retirement (PR SR-366,
`f3651a78`, merged) are done; the selector-guard fold-in is all that remains to
close the issue. Work from a fresh worktree off `main` (`c022d4da` or later);
`SilkRoute-280` has a warm venv on the merged ledger branch if you'd rather reuse
it (update it to `origin/main` first).

## 0. Why this is now unblocked (what SR-366 changed)

The de-stack rescue rung (`power_glyph_destack`, SR-299) clears every cross-net
power-glyph overlap **in production**, but only via the SR-102 rescue ladder. The
overlap floor used to score the *selection frame* (faithful fixed-combo emit,
no rescue), so `four_sided_chip` (×1) and `mcu_quad_decoupling` (×4) stood as
`KNOWN_OVERLAP_CARRIERS` debt. PR SR-366 moved that floor to the honest **shipped**
lens (`run_on_spec` = select + rescue), proved both carriers ship 0, and
**deleted the ledger**. The debt is empty ⇒ the fold-in is unblocked.

## 1. The change itself (one line) + the comment it retires

`kicad_mcp/authoring/sch/boundary_score.py:3210` —

```python
OVERLAY_SHORT_KINDS = (
    ViolationKind.WIRE_OVER_POWER_GLYPH,
    ViolationKind.POWER_GLYPH_ON_BODY,
    ViolationKind.INTER_NET_WIRE_OVERLAP,
    ViolationKind.INTER_NET_POWER_SYMBOL_OVERLAP,   # <-- add (was ratcheted-floor debt)
)
```

Also update the stale comment at `boundary_score.py:~130` (the
`INTER_NET_POWER_SYMBOL_OVERLAP` enum docstring still says "NOT yet folded into
OVERLAY_SHORT_KINDS … the corpus carries known debt … fold once debt = 0" — the
debt is now 0).

**This is NOT a one-line change in effect.** `OVERLAY_SHORT_KINDS` is consumed
by three subsystems (traced 2026-07-18, comment on SR-280). Read §2 before coding.

## 2. Blast radius (traced — this is a SELECTION re-baseline, not a cosmetic add)

Every consumer of `OVERLAY_SHORT_KINDS` / `visual_short_counts`:

1. **Emit-block** `authoring.__init__._scan_visual_shorts` (`__init__.py:802`) —
   **REPORT-ONLY by default.** It only raises (`ValueError`, refuse-to-ship) when
   `strict_visual_short=True`, which is opt-in per design (default False). So the
   fold-in causes **no build-time refusals** on the default path, and SR-366 already
   proved the corpus ships 0 power overlaps. ✅ Low risk.

2. **Selector** `scoring._serialized_visual` (`scoring.py:153`) →
   `visual_short_counts` → consumed by:
   - `selection.py:272` — the candidate-comparison guard, and
   - `registry.py:659` — `_shipped_tuple` → the rescue's `_override_holds` gate.
   Folding the kind in raises the `overlay` count the selector sees for any
   candidate whose **selection-frame** emit ships a power overlap — i.e.
   `four_sided_chip` (×1) and `mcu_quad_decoupling` (×4). **This is the
   sensitive part:** if some *selectable* combo produces fewer power overlaps than
   the current pick, the selector will now prefer it → the recorded combo changes
   → `test_registry_selects_recorded_combo` + `<fx>.combo.json` + emit/selection
   goldens all move. **Measure before assuming.** (Note: destack is a *rescue*
   rung, not a selection candidate — so if NO selection combo avoids the overlap,
   the count rises equally across candidates, relative order is unchanged, and the
   picks stay put. Likely, but must be measured.)
   - *Positive side effect to verify:* the rescue's `_override_holds` overlay slot
     was previously blind to the power overlap, so destack's clearing of it was
     credited only in the legibility tier. With the fold-in, the rescue gate now
     sees destack's overlay win directly — this can only help destack adoption,
     never hurt it. Confirm it doesn't perturb any *other* rescue decision.

3. **Scorecard** `scorecard._overlay_short_count` / `_visual_short_count`
   (`scorecard.py:243,263`) — the H4 ratchet. Folding in makes the `overlay`
   count include power overlaps. Re-check the scorecard tuples in
   `tests/test_sch_gd_scorecard.py` (the `four_sided_chip (0,0,11,7)` /
   `mcu_quad_decoupling (0,0,12,4)` lex rows near line 246-253, plus the
   overlay/visual assertions those tests make) — they measure the SELECTION frame,
   so the two carriers' overlay slot moves 0→1 / 0→4 there even though production
   ships 0. Decide per-tuple: if the scorecard's intent is "what selection
   produces," record the new overlay; if "what ships," switch that assertion to
   the shipped lens like SR-366 did.

## 3. Work plan (measure → re-record → sweep)

1. **Measure selection deltas first (cheap-ish, do before editing goldens).**
   Add the kind, then for all 33 floor fixtures run `_auto_select_levers` (or
   `select_best_levers`) and diff the returned combo against the recorded
   `<fx>.combo.json`. Only fixtures whose selection-frame emit carries a power
   overlap can move — start by checking `four_sided_chip` + `mcu_quad_decoupling`,
   then confirm the other 31 are unchanged. Script template: the lane-A per-rung
   probe (`SilkRoute-247/…/kit_rung_diag_post311.py`) or the tigard adoption probe.
2. **Re-record only what actually shifted** — combo goldens, emit goldens
   (`SCH_GD_UPDATE_GOLDENS=1`), the selection golden (`test_selection_golden_slow`),
   and the scorecard tuples. Each with render+measure review, per the README rule.
3. **Full 33-fixture floor sweep** (`test_sch_gd_power_symbol_overlap_floor` is
   already green from SR-366; add `test_sch_gd_corpus_lethal_floor` +
   `test_sch_gd_scorecard` + `test_override_holds` + `test_power_glyph_destack`).
4. **Gate train** — this IS a schematic-writer-affecting change (boundary_score
   feeds the selector + emit-block), so it gates on the canonical train:
   `PYTEST=$PWD/.venv/bin/pytest scripts/sch_gd_gate_train.sh fast` (tier
   POSITIONAL). Run `pgrep -af sch_gd_gate_train` first; the flock queues but has
   not always stopped interleaving.
5. **PR**, closes SR-280.

## 4. Gotchas (measured this arc)

- **`pcb_to_spec.py validate` / any `entry=single` path is a BARE `_run_once` —
  no selection, no rescue.** The overlap only clears at the production entry
  (`run_on_spec` / `--entry auto`). Don't "confirm" the carriers are clean at the
  wrong lens.
- **Serialize probes at `paper="auto"`, never A4** for boards bigger than A4.
- The floor has 3 pre-existing slow-tier reds on main (`no_regression[lmr33630]`,
  `ratchet[lt3045]`, `ratchet[tps59124]`) — red-for-red at base, not yours.
  Also SR-305 (floor lmr33630 LETHAL 0→1) and SR-306 (selection-golden drift) are
  open heavy-tier debt — don't rediscover them.
- **CI fast-suite auto-cancels on merge now (PR SR-367)** — a merged PR showing
  "test canceled" is NOT a failure.
- Remote branches `fix/280-ledger-honest-lens`, `fix/245-slide-rake`,
  `fix/247-glyph-pierce` are merged but undeleted (delete-branch tripped the
  "main checked out in another worktree" quirk) — clean up when convenient.

## 5. Success = SR-280 closes

Fold-in landed, no selection regression (picks either stable or re-recorded with
review), `test_corpus_cross_net_power_symbol_floor` still green at the shipped
lens, gate train green. `INTER_NET_POWER_SYMBOL_OVERLAP` is then a first-class
member of the single visual-short lethal measure every gate consults — the
anti-Goodhart goal the boundary_score docstring states.
