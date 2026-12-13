# Kickoff 6 — datasheet → recipe (one new no-gold part)

**Goal.** Extend the PDF→recipe corpus by one part: read a manufacturer datasheet as a VLM,
emit a placement **recipe** that binds against the part with **0 unresolved**, and add
held-out tests. Each part is its own files → fully parallel with everything (and with other
datasheet agents — one part each).

**Pattern (the proven loop):** `datasheet_extraction_heldout_c23` — a blind agent-as-VLM read
of `tps546c23.pdf` → `recipes/library/tps546c23.json`, bound 0-unresolved, 4 held-out tests.

## Branch / area
Branch off `main` (recipes are core authoring, present on main):
`git worktree add ../SilkRoute-ds-<part> -b ds-<part> main`. No overlap with the greenfield
or pcb agents.

## Where
- Recipes: `kicad_mcp/kicad_mcp/authoring/recipes/library/<part>.json` (siblings: adp5052,
  ams1117, bq25622, lmr33630, lt3045, lt8640, tps546c23, …).
- Template extractor: `kicad_mcp/_extract_tps546c23_2026-06-19.py`.
- Test pattern: `kicad_mcp/tests/tps546c23_build.py` (+ the 4 held-out tests it adds).

## Steps
1. Pick a part with a public datasheet PDF and an existing/synthesizable KiCad symbol
   (a switcher/LDO/PMIC near the existing corpus generalizes best).
2. **Read the PDF as a VLM** — splice layout fields from the §layout-guidelines TEXT *and*
   the figure (NOT figure alone — figure-only over-reached on tps61235; see the
   `layout_considerations_from_datasheet_text` learning). Capture: companion caps/pin sides,
   keepouts (SW node), pours, loop/proximity intent.
3. Write `recipes/library/<part>.json`; bind it → must be **0 unresolved**.
4. Add `tests/<part>_build.py` + held-out tests (pins/sides/companions/keepout/pours), mirror
   the c23 suite. All NEW files — don't touch others' WIP.
5. Note transfer vs a sibling: architecture transfers, but **pins + sides are per-part**
   (c23 vs c25: companions/keepout shared, pins 0/19 + sides 3/15 did NOT) — read each part.

## Gate
- Recipe binds 0-unresolved; the held-out test suite passes.
- Don't claim a true ε without a gold board (c23 has none yet) — report bind + held-out only.
- ⚠ Parallel-subagent rogue-commit check: if you fan out sub-reads, `git log` after — verify
  no `git add -A` swept in siblings (the TI-corpus 6/16 rogue-commit lesson).

## Run (from `kicad_mcp/`)
```
.venv/bin/python -m pytest tests/<part>_build.py -q
```
