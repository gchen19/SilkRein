# Kickoff: strategic-layout ground-truth grading (BQ25622 / TPS25810 / TPS61235P)

**Status: kickoff / handoff (working scaffolds + verified results).** Written
2026-06-08. Audience: the agent picking up the datasheet-layout ground-truth arc.
This session turned the strategy in `strategic_layout_ground_truth_plan_2026-06-08.md`
into (1) a reviewed, three-part critique, (2) machine-readable per-part rubrics
calibrated against TI's reference designs, and (3) a **runnable** ground-truth
grader, demonstrated end-to-end on a freshly emitted BQ25622 board.

Everything below is on disk under `design/`. Read this, then open the files in the
order in §6.

> **⚠ REVIEW FIXES APPLIED (2026-06-08, after E1).** Three issues from a review of
> this handoff were fixed: **(1)** the `plane_stack` rubric mapping was off-by-one
> — it read PGND on **In2/In3**, but the datasheet's "Internal Layer 2" is KiCad
> **In1.Cu** and a 4-layer stack has no In3. The rubric + runner now use the
> datasheet-faithful stack (PGND on In1.Cu + B.Cu, SW on In2.Cu, no SYS flood),
> matching `evm_measured_findings` and phase17 E1; the demo driver is re-pointed
> to `bq25622_golden` (the faithful recipe). **(2)** the board-only runner is
> promoted to `kicad_mcp/authoring/recipes/ground_truth_runner.py` with a pytest
> (`test_ground_truth_runner.py`). **(3)** the TI EVM PDFs are un-tracked from git
> (kept locally / gitignored — they're copyrighted + bloated shared history). The
> §4 result table below is the *pre-fix* run; see `RUNNER.md` for the corrected one.

---

## 0. TL;DR

- The plan's reframe (**strategic copper as ground truth → router fulfils the
  remainder**) is right, but it's a BQ25622 plan wearing a three-part title.
  Generalising is **not** "re-run E1–E6" — it needs 3 new primitives + claiming
  already-shipped split-ground infra. See §2.
- Ground truth = **measurable invariants**, not a golden image. Each datasheet
  clause → a check with {assertion, oracle, threshold, anti-Goodhart baseline},
  encoded in three rubric JSONs and calibrated against the TI EVM layouts. See §3.
- A working runner (`grade_against_ground_truth.py`) grades a `.kicad_pcb` against
  a rubric. On a freshly emitted BQ board it **passes** the loop metric (−73.3 %
  loop L, real grader) while **failing** the via-stitch checks (no under-IC field,
  1 via/cap) — the E2/E4 gaps, now red tests. See §4.

---

## 1. What this session produced (all under `design/`)

| file | what |
|---|---|
| `strategic_layout_plan_review_2026-06-08.md` | review of the plan vs the 3 datasheets — where it's right, where it's BQ-overfit |
| `strategic_layout_plan_review_2026-06-08_concrete.md` | concrete schema diffs, per-recipe patches, revised E8a/E8b experiments |
| `datasheet_layout_snips_2026-06-08/` | rendered §11/§10 layout pages + figures for all three parts |
| `ground_truth_rubrics_2026-06-08/README.md` | methodology: invariants, via-stitch ground truth, threshold sources |
| `ground_truth_rubrics_2026-06-08/{bq25622,tps25810,tps61235p}.json` | the per-part rubrics (checks + EVM-calibrated thresholds) |
| `ground_truth_rubrics_2026-06-08/evm_ground_truth_sources.md` | the three TI EVM User's Guides (located) |
| `ground_truth_rubrics_2026-06-08/evm_user_guides/` | the 3 EVM UG PDFs + `renders/` of their layer artwork |
| `ground_truth_rubrics_2026-06-08/evm_measured_findings_2026-06-08.md` | what the EVM copper shows (via fields, stitch, etc.) |
| `ground_truth_rubrics_2026-06-08/grade_against_ground_truth.py` | the runner (format-robust parser + handlers) |
| `ground_truth_rubrics_2026-06-08/run_bq_end_to_end.py` | driver: emit genuine BQ board → render → grade with context |
| `ground_truth_rubrics_2026-06-08/RUNNER.md` | runner usage + the BQ end-to-end results |
| `ground_truth_rubrics_2026-06-08/bq_board/` | the emitted BQ recipe+baseline boards + render + results JSON |

---

## 2. The three-part critique (what the plan under-counts)

The recipes already exist and are good: `tps61235.json` has the correct
**output-side** hot loop; `tps61235_split.json` is a **shipped, measured** AGND/PGND
slot split (~49 % Z_t); `tps25810.json` handles REF_RTN isolation as its own net.
So "not much on good results" is about **Phase-A copper generation** (under-IC via
field, fixed hot-loop wiring, multi-via returns), not the recipes — i.e. the plan's
E2–E5, correctly scoped.

What's genuinely missing, as exact schema additions (details + diffs in the
`_concrete.md`):

1. **`current_a` → ampacity width.** Every wide net uses a magic `width_mm`;
   ampacity is `deferred` in the compiler. TPS25810 states "2× full-load current".
2. **`topology` tag + hot-loop polarity lint.** `hot_loop` is a free net list;
   correct today but unguarded (boost output-side vs buck input-side).
3. **`short_nets` (ESD/length bound).** TPS25810 CC1/CC2 aren't in the recipe at
   all — short, ≤1–2 via, no stubs.
4. **Layer count is per-part** (BQ 4-layer, TPS25810 2-layer) — not a fixed target.
5. **Claim the shipped split-ground infra** (`PourSpec` split/slot,
   `isolate_ground_role`, `coupling_grader`) in the plan's inventory + E8.

---

## 3. Ground-truth rubrics + EVM calibration

Each rubric check carries `{assertion, oracle, threshold, baseline}`. "Via
stitching" is **connection-verified** (vias must tie same-net copper on both layers,
0 unconnected), and splits into three distinct checks: **under-IC via field**
(gate on DC return R; count diagnostic), **plane stitch density**, **per-cap return
via count**. Thresholds come from (1) the datasheet's own numbers, (2) the **TI EVM
reference layouts**, (3) the unconstrained baseline.

EVM ground truth (UG PDFs in `evm_user_guides/`, measured in
`evm_measured_findings_2026-06-08.md`):

- **BQ25622EVM (BMS050, 4-layer, UG SLUUCK2):** dense under-IC via field (~12–20),
  per-cap return **arrays of 4–20** vias, uniform plane-stitch grid + perimeter
  ring, BTST/parts on the back. Confirms the 4-layer target.
- **TPS25810EVM-745 (2-layer, SLVUAI0):** ~16-via thermal-pad field → bottom GND.
- **TPS61236EVM-676 (covers TPS61235, SLVUAD0):** output cap bank on the IC layer;
  **light** bottom-GND stitch (2-layer reference < the recipe's 4-layer stack).

⚠ TI does **not** publish Gerbers for these EVMs — the UG artwork (no scale bar)
gives counts/relative pitch; exact mm pitch / trace width is marked
`evm_pending_gerber` (E2E-request the Gerbers, or anchor to the WQFN body size).

---

## 4. The runner — verified end-to-end on BQ25622

`grade_against_ground_truth.py <rubric.json> <board.kicad_pcb>` → PASS/FAIL/SKIP/
TODO/REQUIRES_PIPELINE table + results JSON (exit ≠0 on any gate FAIL). Self-contained
S-expr parser; pad-polygon point-in-poly for the under-IC field (reuses the y-down
`R(−deg)` transform — verified by self-test for rotation + B.Cu mirror). The
parser resolves **both** net forms (numeric `(net 11)`+table and name `(net "GND")`).

Pipeline-context handlers call the real graders when `run_bq_end_to_end.py` hands
them a build context (`grade_recipe_compliance`, `grade_pour_compliance`,
`grade_route_compliance`, `compare_grades`).

**Verified BQ result** (genuine WQFN-HR-18, recipe vs unconstrained baseline):

```
PASS   hot_loop_input      Σ mounting-loop L 7.05 nH vs 26.39 nH = -73.3%  (real grader)
PASS   plane_stack         PGND In2+B, SYS F, SW inner — present
PASS   plane_stitch_pgnd   7 layer-spanning GND vias
PASS   layer_count         4
FAIL   under_ic_via_field  0 GND vias under U1 courtyard (no exposed pad)        -> E2 gap
FAIL   per_cap_return_vias 1 GND via/cap on C1..C7 (datasheet wants several)     -> E4 gap
PART   i2c_away_from_sw    unrouted board
PART   ref_continuity      unrouted board
TODO   sw_inner_drop       via-tie + top-island area
PIPE   btst_backside       board-only check not yet written
SKIP   connectivity        kicad-cli not on PATH
```

The thesis on one board: recipe **passes** placement/loop, strategic via copper is
**measurably absent**. The render (`bq_board/bq25622_recipe_board.png`) shows one
GND via per cap, none under U1.

---

## 5. Prioritised next steps

1. **E2 — `generate_thermal_via_field` / under-IC GND vias.** The headline gap;
   the runner already FAILs it. For BQ/RWL (no exposed pad) the field is under the
   courtyard near the GND pin. Gate on DC return R, not count.
2. **E4 — multi-via cap returns.** Add `Companion.gnd_stitch_vias:int`; `return_vias`
   stamps that many. Runner's `per_cap_return_vias` already gates ≥2.
3. **Schema fields** from §2: `current_a`/ampacity, `topology`+lint, `short_nets`.
   Small, each with a runner check + grader.
4. **Move the runner into the package** (`kicad_mcp/authoring/recipes/ground_truth_runner.py`)
   and add a pytest that gates the BQ board (and wires `btst_backside`, `sw_inner_drop`).
5. **Route a board** (Freerouting) to turn the two PARTIAL route checks
   (continuity, SW↔I2C clearance) into real PASS/FAIL.
6. **Fill `evm_pending_gerber` thresholds** if Gerbers are obtained.

---

## 6. How to run (read order + commands)

Read: this file → `strategic_layout_plan_review_2026-06-08*.md` →
`ground_truth_rubrics_2026-06-08/README.md` + `RUNNER.md` → the rubric JSONs.

```bash
# board-only grade (any .kicad_pcb), no package needed:
cd design/ground_truth_rubrics_2026-06-08
python3 grade_against_ground_truth.py tps61235p.json \
  ../../kicad_mcp/tests/datasets/phase17_tps61235/recipe.routed.kicad_pcb

# full end-to-end (emit genuine BQ board + grade with real graders):
#   sandbox deps (one-time): pip install --break-system-packages sexpdata networkx numpy KicadModTree
#   build_sch is stubbed (PCB path needs no stock symbol libs)
PYTHONPATH=../../kicad_mcp python3 run_bq_end_to_end.py
```

---

## 7. Honest carry-over / gotchas

- **Net-format duality is load-bearing.** Emitter writes numeric `(net 11)` + a
  `(net 11 "GND")` table; routed fixtures use name `(net "GND")`. The runner's
  `_net_resolver` handles both — without it every via-stitch check silently reads 0.
  (Mirrors the CLAUDE.md format-version gotcha.)
- **None of the 3 parts has a central exposed pad** in these footprints (WQFN-HR-18
  largest pad 0.20 mm², RWL 0.55 mm²). The "under-IC field" is under the **courtyard
  near the GND pin**, not in an EP. The in-pad PASS path is validated by a synthetic
  self-test, not a real board.
- **Pad-polygon transform**: y-down `R(−deg)`, footprint owns pad rotation, B.Cu
  mirror — reuse `pcb/footprint_geom._rotate2`, don't re-derive (the `+deg` form
  y-mirrors 90°/270° parts ~6.6 mm).
- **Sandbox vs host.** The repo `.venv` is macOS; the Linux sandbox needs the pip
  installs above. `kicad-cli` is **not** in the sandbox → `connectivity` SKIPs
  (it's the only valid connectivity oracle — never a hand-rolled count).
- **mm thresholds** (stitch pitch, SW top-island area, DC return R) are
  `evm_pending_gerber` — honest placeholders, not guesses.
- **Anti-Goodhart, still:** grade the electrical ground truth (loop L/area, via-field
  return R, Z_t, continuity), never pixel similarity to the datasheet figure.
