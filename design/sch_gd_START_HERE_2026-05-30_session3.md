# sch_gd — START HERE (session-3 on-ramp). Written 2026-05-30, end of session 3.

Supersedes `sch_gd_START_HERE_2026-05-30_session2.md`. Read this first.

## State (verified at session end)
- Worktree `~/sch-gd-review/kicad_mcp`, branch `schematic-gd`, HEAD
  **`0d27c64`**, pushed to `origin/schematic-gd`. Tracked tree clean.
- Full gate **302 passed** (count grew from 293 because a concurrent agent
  pushed 3 commits — PWR_FLAG de-stack `30a1242`, floating-pin repair `bb510ba`,
  honest-area lever selector `7976c76` — that I rebased under).
- Generator still CORRECT: all 8 fixtures lethal/HARD=0 (my change is metric-only).

⚠ NOTE: this worktree was once accidentally deleted and recreated via
`git worktree add ~/sch-gd-review schematic-gd` + `ln -sfn
~/SilkRoute/kicad_mcp/.venv kicad_mcp/.venv`. The commit objects
survived (shared object DB); untracked design docs/scripts were regenerated from
the session transcript. LESSON: commit design docs + scripts so a worktree
deletion can't lose them.

## What shipped this session (one commit: `0d27c64`)
**Corrected the session-2 "next focus" and fixed it.** The session-2 doc said
the metric-eyeball gap was a missing DENSITY axis. I MEASURED that
(`scripts/density_probe_20260530.py`) and **refuted it**: GOLD packs bodies
*tighter* than ours. Real cause: the metric is **blind to foreign-glyph-over-
pin-text crowding** — a VCC glyph / "100nF" value annotation / foreign body on an
IC's pin numbers. The scorer classifies `pin_text × {label, wire}` but exempts
`pin_text × {body, power_symbol, free_text}`, and `PIN_TEXT` isn't a raw-scan
kind. Foreign-pin-text-crowd area: **GOLD = 0 on all 8**, ours 4–14 mm².

Fix: source (2b) in `area_weighted_legibility_cost` (`legibility.py`),
`pin_text_crowd_weight = 2.0`, same-symbol exempt via `_symbol_owner`.
**Metric-only** — scorer / lex / accept-gate / all-8-lethal-HARD=0 untouched;
IncrementalScorer byte-identical (delegates the area-cost). Outcomes: four_sided
refine 3.31 (fake) → **14.26** honest (gold 0.32); **mcu glyph-onto-pin-text
regression eliminated**; four_sided refine clears 2/5 glyph-on-pin-text overlaps
(9.79→5.47). Detail: `design/sch_gd_pintext_crowd_metric_2026-05-30.md`.

## THE PLACEMENT TRACK — SCOUTED, 4 targeted fixes KILLED (see scout doc)
`design/sch_gd_placement_scout_2026-05-30.md`. The honest metric shows our output
carries 4–14 mm² of foreign pin-text crowd that gold scores **0**. The crowd is
HETEROGENEOUS (power_symbol: four_sided/mcu; free_text=cap value text: bq/crystal;
label: dual_ldo/signal_bus — already scored). Four targeted fixes implemented,
MEASURED, REVERTED (tree clean at the metric-fix commit):
- **power_avoid_pin_text** (SOFT pin-text band in the power placer): byte-identical
  NO-OP. Crowd glyphs forced to fallback at-pin positions; `_pwr_footprint` models
  only the outward extent so the placer is blind to the inward pin-text overlap.
- **cap clearance** (total-SOFT guard + mult=3.0 reach on legibility_refine): bq
  crowd→0 but total SOFT 10→16 — `wire_hygiene` (glue:1768) runs AFTER
  legibility_refine (glue:1723) and re-routes the displaced cap's wire.
- **annotation-avoid-pin-text v1/v2** (serializer, move just the value text): v1
  wins bq (4.49→0, lex held) but regresses crystal SOFT 7→10; v2 (surgical) fixes
  crystal but bq win vanishes (no-op — bq cap boxed in, no fully-clear side).

**Conclusion: pin-text crowd is JOINT-PLACEMENT-BOUND** (concrete mechanisms now).
The metric correctly MEASURES it; closing it needs joint cap+wire+glyph+annotation
placement with a global score gate — not a post-hoc local nudge.

### ▶ NEXT leads (if continuing the placement track)
- **joint placement in solve_layout** (the real fix): place cap + its wire + its
  glyph + its annotation as a unit with pin-band-aware spacing and a global score
  gate. The only thing that can fix power_symbol crowd (four_sided/mcu) AND the
  free_text crowd without the win-one-regress-one wall.
- Validation target stays crisp: `foreign-pin-text-crowd → 0` per
  `scripts/pintext_crowd_probe_20260530.py`; re-render + eyeball.
- ⚠ R1 NO-GO killed a pre-route position-only proxy; the lead above is targeted
  (per-element pin-band clearance) with a gold-anchored objective the proxy lacked.

## How to run (mandatory)
- venv: `~/SilkRoute/kicad_mcp/.venv/bin/python` (symlinked as the
  worktree's `kicad_mcp/.venv`). Run from cwd `~/sch-gd-review/kicad_mcp`.
- Gate: `... -m pytest tests/test_sch_gd_scorecard.py tests/test_sch_gd_scaffold.py
  tests/test_obstacle_pool.py tests/test_boundary_score.py
  tests/test_solar_charger_regression.py tests/test_schematic_inspect.py
  tests/test_schematic_refine.py tests/test_incremental_score.py
  tests/test_pool_from_geometry.py tests/test_power_glyph_refine.py
  -p no:cacheprovider -q` (302 expected, ~16 min).
- Honest metric: `area_weighted_legibility_cost(score_pool(build_pool_from_sch(
  sch), detect_net_merge=True), pool).total` (now includes pin-text crowd).
- Probes: `scripts/{density_probe,pintext_crowd_probe,breakdown_probe,
  pintext_geom_probe,clearance_sweep,power_pintext_ab,render_triples,
  render_all8_session3}_20260530.py`. Renders: `renders/sch-gd-session3-20260530/`.

## Process lessons reinforced
- MEASURE, DON'T PREDICT — the density hypothesis was plausible + cited a real
  clincher and was WRONG; `density_probe` killed it in ~10 min before any code.
- A gold-anchored discriminator (gold=0 on all 8) both confirms the cause and
  gives the placement track an objective target.
- Every local serializer/placer lever for pin-text crowd hits the same
  win-one-regress-one / no-op wall → it's joint-placement-bound. Don't keep
  trying local nudges; the next real move is solve_layout-scale.
- Shared branch: it advanced 3 commits mid-session — REBASE, re-run the full
  gate, fast-forward push. Never overwrite.
- COMMIT design docs + scripts (a worktree deletion lost the untracked ones).
