# SR-1672 — `engine="legacy"`: retire, do not decompose

**Date:** 2026-09-23 · **Tree:** `origin/main@c56133f5` · **Decision: RETIRE, staged —
deprecate now, remove once four gaps close. Do not file the kind-B decomposition of
`legacy_emit.build_sch`.**

`authoring/sch/legacy_emit.py::build_sch` is 3,520 lines, 95 % of a 3,622-line file, the
largest function in the tree after `_run_once`. It is the `engine="legacy"` schematic emitter.
SR-1672 asked whether to decompose it under SR-1663 or retire the engine. This note is the
measurement and the decision; the retirement itself is tracking issue SR-1727 and its five
children (SR-1728–SR-1732), filed with this note.

## 1. What still takes the legacy path today

Everything below was measured on `origin/main@c56133f5`; commands are in §6.

### 1a. `engine="auto"` falls back to legacy for two inputs — one of them by mistake

`project_builder_options._resolve_engine` (and its twin in `sch/hierarchy.py`) resolve
`"auto"` to `"sch_gd"` for every dict spec **whose refs are unique**, else `"legacy"`:

| input | why it falls back | is legacy actually better there? |
|---|---|---|
| a `CircuitSpec` object instead of the JSON dict | sch_gd's `run_on_spec` reads `_lib_symbols` off the dict and re-parses non-strict; a `CircuitSpec` carries neither | **No.** It is a plumbing gap: the caller already had a dict at some point. 20 test call sites pass a `CircuitSpec` (`build_project(parse_spec(...))`), no package caller does. |
| a spec with **duplicate refs** — the SR-229 per-unit form (`ecc83/spec_units.json`, `pic_programmer/spec_units.json`) | SR-968: "the sch_gd net_merge oracle is blind on multi-unit netlists" | **Partly stale.** SR-1038 taught sch_gd the per-unit form (`_expand_multi_unit_instances` at glue entry) and the multi-unit gate says so: *"BOTH engines now expand sibling entries."* The one shape the gate still refuses on sch_gd is a **single-entry** multi-unit part whose extra units have **congruent pin positions** (their coincident emission would fuse nets); it recommends per-unit entries or legacy. And the inverse holds too: `opamp_noninverting` (an LM358 with one entry) **refuses on legacy** (`MultiUnitEmissionError`) and **builds on sch_gd** (3.9 s). The fallback rule keys on duplicate refs, which is neither of those shapes. |

### 1b. Explicit `engine="legacy"` — the package has two callers, and neither wants a schematic

| caller | why | what it needs |
|---|---|---|
| `recipes/place_best.py:249, 434` | *"the sweep scores the BOARD; the schematic engine is irrelevant here and the flipped default would re-run the sch_gd pipeline once per seed × strip arm. Pin legacy for the sweep builds; the WINNING build is re-emitted by the caller's own engine choice."* | a `.kicad_pro` + `.kicad_pcb` fast, no schematic |
| `pcb/toys.py:537, 548` | *"fixed toys still go through `build_project` so the spec's design rules land in the .kicad_pro/.kicad_dru (`build_pcb` alone emits a board on KiCad defaults — 0.2 mm clearance — not the toy's rules)"* | the same |

Both are **speed**, and both are workarounds for `build_pcb` not writing the project rules.
The legacy engine is their fastest way to a board — not a schematic anyone reads.

### 1c. The knobs only legacy honours

`build_project` threads thirteen keywords that only the legacy writer consumes: the nine SR-709
experimental flags (`use_trace_solver`, `direction_aware_labels`,
`relocate_labels_off_foreign_wires`, `use_bus_recognition`,
`use_keepout_aware_power_placement`, `use_cluster_local_routing`,
`use_iterative_emit_refinement`, `use_trace_optimizer`, `use_cluster_architecture`),
`honor_spec_positions`, `global_nets`, `hierarchical_nets` (sch_gd receives `global_nets` only
from the SR-1277 single-sheet promotion) and `preserve_edits` for the legacy lock. SR-709 measured
the nine on 2026-08-05 and kept them **documented, not promoted**: none is exposed at the MCP
surface, none was ever a promotion candidate, and sch_gd has its own lever system (SR-708 /
SR-1155 / SR-1438) for the same concerns. `use_trace_solver` is the only one with breadth (19 test
files); `relocate_labels_off_foreign_wires` is the only one with a recorded A/B win, on legacy.

### 1d. The test surface

| surface | count |
|---|---|
| test files passing `engine="legacy"` explicitly | **56 files, 175 call sites** |
| the gate train's `legacy` group (SR-709; every file that drives the legacy writer with its flags ON) | **28 files** — 19 of the 56 are in it, 37 are not, 9 of the group pass no explicit engine |
| test call sites feeding a `CircuitSpec` to `build_project` (auto → legacy) | 20 |
| multi-unit per-unit fixtures | 2 (`ecc83`, `pic_programmer` `spec_units.json`) + 3 test files |
| `ci_deselect.py` entries mentioning legacy | 0 |

By subject, the 56 explicit files are mostly *legacy-writer* tests (11 `trace_*`, the `sch_*`,
`pwr_*`, `strict_*` families): they test the thing being retired, not something else through
it. The rest pin legacy for speed the way `place_best` does.

### 1e. What the legacy engine costs the tree

* **Quality.** The SR-710 criterion-4 table (`design/legacy_vs_sch_gd_lex_2026-08-14.md`):
  over 100 fixtures sch_gd **IMPROVES on 99** and regresses on 1 — lmr33630, the documented
  SR-877 trade, where the legacy sheet scored cleaner because U1.2 was *silently
  disconnected*. sch_gd's netlist is spec-equivalent on all 100 in the production frame,
  "an oracle … legacy has never passed corpus-wide". The strict gates say the same thing in
  code: `resolve_strict_defaults("legacy")` is report-only on all four families because
  "its corpus is still not at zero" (SR-707, SR-543).
* **Size.** `legacy_emit.py` 3,622 lines, one 3,520-line function; plus 13 modules under
  `authoring/sch/` that nothing outside the legacy closure imports — `pin_local_decoupler`,
  `pre_emit_obstacle_map`, `cluster_topology` and ten of the `sch/placement/*` stages —
  **2,213 lines**. (`sch/placement/__init__` itself is shared: `_plan_sheets` uses
  `_compute_half_extents`; the deletion is the closure, not the package.)
* **Maintenance.** 11 commits touched `legacy_emit.py` in the last 90 days — every one a fix
  that had to be made twice, once per engine (SR-1550, SR-1102/SR-1411, SR-1390, SR-1092, SR-1101, SR-1042,
  SR-1032 …). That is the real bill: two writers, one spec.

### 1f. Speed — the one thing legacy wins, by a lot

| reference | parts | legacy | sch_gd |
|---|---|---|---|
| rc_lowpass | 3 | 0.3 s | 0.9 s |
| ldo_3v3_board | 7 | 0.1 s | 7.3 s |
| timer_555_pwm | 9 | 0.2 s | 35.7 s |
| opamp_noninverting | 5 | *refuses* (single-entry multi-unit) | 3.9 s |
| tps546c23 | 26 | (sub-second, from SR-1668's corpus) | > 900 s, timed out |

sch_gd's lever selection is the cost, and it is the cost of the quality above. The callers in
§1b do not want that quality; they want a board.

## 2. The decision

**Retire.** Decomposing a 3.5k-line function on a path we mean to retire would be the most
expensive way to keep two writers. The measured reasons legacy is still selected are not
schematic reasons: a missing "board only" build mode, a `CircuitSpec` plumbing gap, a stale
multi-unit fallback rule, and a test corpus that tests the legacy writer itself. Each is
closable on its own, none needs the legacy engine to exist once closed, and closing them
deletes ~5.8 k lines plus the second copy of every future schematic fix.

**Not decompose.** No kind-B child is filed for `build_sch`. Its size stays frozen by the
SR-1665 ratchet (a function ≥ 400 lines may not grow), which is the right amount of care for
code with a removal date.

## 3. The retirement plan — SR-1727's children

Order matters: 1–3 remove every *package* reason to select legacy; 4 is the deprecation the
user sees; 5 is the deletion.

1. **SR-1728 — a board-only build mode** — `build_project(schematic=False)` (or `engine="none"`):
   parse → recipes → rules → `.kicad_pro` + `.kicad_pcb` (+ `.kicad_dru`), no schematic,
   no lock. Re-point `place_best` and `toys` at it. This is also the honest fix for the
   `build_pcb`-lacks-project-rules workaround both cite. Gate: the SR-1668 characterization
   corpus, `.kicad_pcb` / `.kicad_pro` byte-identical to today's legacy sweep builds.
2. **SR-1729 — sch_gd for a `CircuitSpec` input** — either accept it (the spec dict is recoverable:
   `pcb_to_spec` already round-trips a board; a `CircuitSpec` → dict is the smaller half) or
   have `"auto"` *refuse* a `CircuitSpec` with the remedy, never fall back silently. Then the
   20 test sites move to dict specs.
3. **SR-1730 — retire the duplicate-ref fallback** — `"auto"` → sch_gd for the SR-229 per-unit form
   (sch_gd handles it since SR-1038); the multi-unit gate keeps refusing the one coincident-
   unit shape, with the per-unit-entries remedy and *no* "or engine='legacy'" clause. SR-968's
   net-merge-oracle caveat is re-measured on `ecc83` / `pic_programmer` first.
4. **SR-1731 — deprecate `engine="legacy"`** — `_resolve_engine` (and the hierarchy twin) emit a
   `DeprecationWarning` naming this note; the MCP `build_project` docstring says so; the
   thirteen legacy-only keywords are documented as deprecated with the engine. The gate
   train's `legacy` group keeps running until 5.
5. **SR-1732 — delete** — `legacy_emit.py`, the 13 closure-only modules, `sch_writer`'s legacy dispatch
   and the thirteen keywords; migrate or delete the 56 explicit-legacy test files (the
   legacy-writer families go; the speed-pinned ones move to 1); drop the `legacy` gate-train
   group and the `legacy` column of `legacy_vs_sch_gd_lex.py`; `resolve_strict_defaults`
   loses its second table.

What is **not** on the list: promoting any of the nine flags to sch_gd. SR-709 already found no
promotion candidate among them, and sch_gd's levers cover the same ground; if one of them
turns out to be missed after 5, that is a new, measured issue, not a carry-over.

## 4. Risks and what would change the decision

* **Speed for interactive use.** sch_gd at minutes per build is the cost of quality, and it
  is on the sch_gd lane to bring down (SR-708's budget is the knob). Retirement does not make
  it worse — it removes the *unadvertised* fast path. If a user-facing "fast draft" mode is
  wanted, it should be a sch_gd budget preset, not a second writer.
* **A legacy-only capability we have not measured.** The SR-709 table and this census found
  none; if child 5 finds one, it comes back as an issue with a fixture.
* **A regression in the per-unit multi-unit form on sch_gd** (child 3). The re-measurement
  is a precondition, not an afterthought.

## 5. Bottom line

Legacy is selected today for speed and for two plumbing gaps, not for what it draws. Close
the gaps, deprecate, delete. The 3,520-line function is not decomposed; it is removed.

## 6. How this was measured

```
git grep -nE "engine *= *[\"']legacy[\"']|== \"legacy\"" -- kicad_mcp/kicad_mcp   # package sites
git grep -lE "engine *= *[\"']legacy[\"']" -- kicad_mcp/tests | wc -l             # 56
git grep -cE ... | awk sum                                                        # 175 sites
sed -n '/^LEGACY_FILES=/,/"$/p' kicad_mcp/scripts/sch_gd_gate_train.sh            # 28 files
python - (ast import graph, closure under kicad_mcp.authoring.sch. from legacy_emit;
          modules with no importer outside the closure)                          # 13 = 2,213 lines
build_project(spec, engine=...) timed on five hand-authored references, PYTHONHASHSEED=0,
          timeout 900 s (tps546c23 sch_gd did not finish)
design/709_legacy_experimental_flags_2026-08-05.md, design/legacy_vs_sch_gd_lex_2026-08-14.md
```
