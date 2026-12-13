# Next-session kickoff — SR-188: integrate to main, then re-measure at scale

Branch `feat/sch-gd-heldout-corpus`, worktree `agent-a55fa591f7e7e80a1`
(own `.venv`). Written 2026-07-14 after the SR-249/SR-271 netlist-exactness arc.
Evidence: `design/sch_gd_249_track_touch_ban_2026-07-14.md`.

## 0. Start-here state

- Everything pushed through `2fda149a`. **SR-249 AND SR-271 CLOSED** — fix chain
  `b46656d6` (router track-touch ban + `detect_net_merge_pins`) →
  `727b5780` (repair-pass touch ban) → `7a64d087` (bypass-bank
  oscillator-net guard + label both-sides) → `3c3f5a1a` (**terminal emit
  gate**, default ON, selection-neutral). **All 6 held-out boards
  netlist-exact** (kit flipped last, diag lethal 27→21).
- Committed goldens byte-identical through the whole arc; last gate train
  fast GREEN 478 (`logs/gate_train/20260714-150634-fast`).
- Netlister fuse GROUND TRUTH (kicad-cli 10.0.0, measured): shared vertex /
  collinear FULL containment / junction-at-touch fuse; partial overlap and
  junction-less T do NOT. `net_fuse.py` implements exactly this; its junction
  mirror is parity-pinned to `serialize._junction_points_from`.

## 1. FIRST: integrate with main (measured 2026-07-14 ~16:30)

Facts, not guesses:

- merge-base `7bb24039` (2026-07-11) — branch **41 ahead**, main **114
  ahead** (main is HOT: SR-268–SR-274 merged today by other sessions).
- **The SR-192/SR-102 label stack is ALREADY ON MAIN**: PR SR-231 merged
  `feat/192-s0-label-justify` (S3 default-ON + S0 lever), SR-270 the rescue
  ladder (`rescue_levers`, HARD 35→23 on the 33-floor sweep), SR-273 the S0
  `label_outward_justify` rescue rung (`af7af0eb`). Do NOT re-merge the old
  192 branch — pull main.
- 8 files touched by BOTH sides (`boundary_score.py`, `glue.py`,
  `selection.py`, `serialize.py`, `occupancy.py`, `power_glyph_refine.py`,
  `obstacle_pool.py`, held-out `SCORECARD.md`) but `git merge-tree` dry-run
  shows **0 textual conflicts** — different regions.

Plan:

1. `git merge origin/main` into this branch. Textual conflicts: expect none;
   `SCORECARD.md` may need regeneration rather than a union.
2. Validate the MERGED tree semantically (textual-clean ≠ behavior-clean —
   main's rescue ladder + S0 rung and our terminal gate / hygiene / repair
   changes act on the same emission): new-test files
   (`test_sch_gd_track_touch`, `test_net_fuse_gate`, `test_net_merge_detector`,
   `test_bypass_bank_detect`) + goldens + netlist w/ deselects, then
   **gate train fast** (`PYTEST=$PWD/.venv/bin/pytest
   scripts/sch_gd_gate_train.sh fast` — tier POSITIONAL, bare pytest trap).
   Golden drift on the merged tree is possible (both sides shift emission);
   re-record only with per-fixture justification.
3. Re-merge main immediately before opening the PR (it moves fast), then
   **PR `feat/sch-gd-heldout-corpus` → main**: the 41-commit arc = S9–S11
   perf caches (S6-b1/c/e) + SR-249/SR-271 netlist-exactness + terminal gate +
   held-out artifacts/docs.
4. After the PR merges: one held-out spot-check ON MAIN (interf_u ~6 min;
   kit 80 min optional) to confirm netlist-exactness survives the union.

⚠ SR-267 (shared self-hosted venv race) was filed today — avoid running suites
concurrently with other sessions' CI where possible; the flock only covers
gate trains.

## 2. Then: re-measure at scale (the free win)

The held-out sweep has never seen main's label stack. After the merge, run
`scratchpad/heldout_sweep.sh` (bq/esp_prog/sonde_u/interf_u quick; tigard/kit
long) and re-measure:

- `label_over_pin_text` was **80% of all SOFT** (826/1034). Main's S3 +
  rescue ladder measured LoPT 250→143→1 on ITS corpus — quantify what it
  does at held-out scale. This replaces the old "SR-192 at scale" work item.
- Regenerate `SCORECARD.md` + commit as the new baseline.

## 3. The queued lanes (pick by appetite, kickoff-§3 lineage)

- **paper="auto"** (cheapest, ~1 slice): smallest `_PAGE_DIMS` page fitting
  the content bbox in `serialize.py` (A3 exists; `_center_translation`
  already computes the bbox). Kills the tigard/kit A4-overflow mode
  (frame mid-content, parts off-page). Byte-identical for boards that fit A4.
- **sonde_u congestion hotspot** (research-first): 16 lethals = ONE 74LS125
  pin-field funnel. Diagnose WHY before proposing a lever; toy = quad-buffer
  with 8 fan-in nets.
- **SR-217/SR-228 refine-guard default-ON**: byte-proof over the full 33-fixture
  floor set + the selection-path decision (final-emit-only is the likely
  shape; guard adjudicated 3/3 correctly at held-out scale).
- **kit's `inter_net_power_symbol_overlap` ×12** — now the TOP held-out
  lethal class (≥160-part power-glyph stacking, SR-188).
- **Smaller, scoped by this arc**: (a) extend the touch ban into the
  wire_cleanup accept gates (28 residual NON-merging touches; lt3045's
  hygiene trade is the pattern); (b) `detect_oscillator_motifs` fails on a
  bias-resistor crystal (kit) — fixing it restores an idiomatic crystal
  layout instead of label fallbacks; (c) power-side conversion lever for
  power-only fused groups (theoretical — none observed; diag anomaly
  surfaces them).

## 4. Box + hygiene notes

- Held-out walls (contended box): interf_u ~6–13 min, kit ~68–80 min —
  background + notification, never poll.
- Terminal-gate model gotchas for whoever touches it: junction rule mirrors
  the serializer (wires-only coincidence/T + PWR_FLAG de-stack dot — keep the
  parity test green); wire net strings are UNTRUSTED (template-qualified);
  a wire ending on another net's PIN TIP is a bond no label conversion of the
  OTHER net can clear (the gate converts both — correct).
- Render/eyeball loop mandatory for geometry changes; annotate-defects
  overlay gets merge sites from the pin-colored detector.
