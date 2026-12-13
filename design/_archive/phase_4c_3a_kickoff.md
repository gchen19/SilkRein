# Next-session kickoff prompt — Phase 4c-3a

Copy the block below verbatim into the first message of the next Claude
Code session. Keep the `▎` prefixes — they render as a callout.

---

▎ Context: kicad_mcp at `~/SilkRoute/kicad_mcp`, current
▎ main HEAD is `d56bf84` (commit: "Phase 4c-1c: scale sheet area to part
▎ count + MLX90640 scale test"). 71 schematic-side tests green; 313 total
▎ tests last full run. Python venv at `kicad_mcp/.venv/`.
▎
▎ Task: implement **Phase 4c-3a — multi-sheet partitioning + cross-sheet
▎ labels via globals (R9, R17, R19, R11)**. The within-sheet rule engine
▎ shipped in 4c-1a/1b/1c works to ~25 parts; the MLX90640 scale test at
▎ 61 parts proved single-sheet has hit its limit. solar_charger (4 sheets,
▎ 115 parts, all-globals cross-sheet) is the primary testbed for this slice.
▎
▎ Read in order:
▎ 1. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4c_1abc_shipped.md`
▎    — what landed in the prior session; full inventory of files of record.
▎ 2. `design/phase_4c_phasing.md` §4c-3a — phase definition, eyeball bar,
▎    exit criteria, regression watchdog (re-render MLX90640 + canaries).
▎ 3. `design/phase_4c_intent_scope.md` §rules — R8 (hierarchical, deferred
▎    to 4c-3b), **R9 (globals — primary), R11 (DNP visibility), R17
▎    (root-sheet block layout), R19 (sheet-local label precision)**.
▎ 4. `design/phase_4c_known_issues.md` — K1/K2/K6/K7/K8/K9/K10 still open;
▎    K6 (subsystem overlap with author edits) gets exercised here.
▎
▎ Then read these to understand the existing multi-sheet plumbing 4c-3a
▎ builds on (Phase 4b-3 + 4b-8 already shipped):
▎ - `kicad_mcp/kicad_mcp/authoring/sch_writer.py::build_multi_sheet_project`
▎   — root sheet + sub-sheet emission already wired; we extend it.
▎ - `kicad_mcp/kicad_mcp/authoring/sch_extractor.py::extract_multi_sheet_spec`
▎   — already walks `(sheet …)` blocks and tags PartSpec.sheet.
▎ - `solar_charger/solar_charger.kicad_pro` — primary testbed. 4 sheets:
▎   `solar_charger` root, `charger_and_usb_pd`, `mcu_touch_display`,
▎   `eink_touch_display`. Cross-sheet via `global_label`, NOT
▎   `hierarchical_label` — author intent is "this signal is project-wide,"
▎   not "this is a port between exactly two sheets." Honor that.
▎
▎ Exit this session with:
▎ - **R9 (globals)**: `_emit_global_label` + cross-sheet net detection.
▎   For any net with endpoints on parts in ≥2 different sheets that
▎   isn't already a power rail, emit `(global_label "name" (shape …))`
▎   on each participating sheet at every endpoint. Direction shape
▎   inferred from spec hint or defaulted to `bidirectional`. R0 spec
▎   field `net_style` (per-net override: `auto|global|hierarchical|local`)
▎   should land here as the per-net escape hatch.
▎ - **R17 (root-sheet block layout)**: `(sheet …)` blocks on the root
▎   laid out per the 2D grammar (power top-left, MCU center, peripherals
▎   middle-right, connectors right edge). Sheet bbox sized by part count
▎   inside; root sheet uses A3 paper.
▎ - **R19 (label precision)**: nets fully contained on one sheet emit
▎   `(label …)` only — never auto-promote to global when the net stays
▎   local. Already enforced; add a regression test.
▎ - **R11 (DNP visibility)**: parts with `dnp: True` get a red
▎   `(text_box "DNP" …)` callout adjacent. Tests with a synthetic
▎   2-variant canary.
▎ - **Partitioner**: pack-threshold-driven assignment of subsystems to
▎   sheets per `phase_4c_intent_scope.md` 4c-3 (60% sheet-area threshold;
▎   small subsystems co-habit a sheet, separated by 4c-1a boundary boxes;
▎   `force_own_sheet: bool` per-subsystem override).
▎ - **Re-emit solar_charger** with role/subsystem/net_style annotations
▎   inferred from source. Snapshots into `renders/phase_4c_3a/`:
▎   - `author_render/<sheet>.png` for each of the 4 author sheets
▎   - `naive_emit/<sheet>.png` (4c-1c rules, no R9/R11/R17 yet)
▎   - `after_R9_R11_R17/<sheet>.png` per emitted sheet
▎   - `surface_report.md` documenting what worked, what regressed,
▎     and the pivot signal (per `phase_4c_phasing.md` 4c-3a exit
▎     criteria — sheet count matches, ≥95% per-sheet net membership
▎     match, ERC clean across all sheets).
▎ - **Regression**: re-render MLX90640 single-sheet (4c-1c snapshots
▎   stay byte-identical) + the 4 canary specs (un-annotated → byte-
▎   identical). Existing 71 schematic-side tests still green.
▎ - **Tests** in `tests/test_authoring_hierarchical.py` (or new
▎   `test_phase_4c_3a.py`): ≥6 new tests covering global emission on a
▎   3-sheet synthetic spec, R0 net_style overrides, R11 DNP callout,
▎   partitioner with one large + two small subsystems → 2 sheets, etc.
▎
▎ Don't touch:
▎ - The within-sheet rule engine (R1/R2/R3/R4/R5/R7/R10 + role grammar)
▎   — it shipped clean in 4c-1c. Modifications belong in K-issue
▎   continuation, not 4c-3a.
▎ - R8 (hierarchical_label with directional shape). solar_charger uses
▎   globals; R8 is 4c-3b's domain. Test with `kicad_demos/complex_hierarchy/`
▎   in 4c-3b, not here.
▎ - Bus emission (R6). 4c-3.5 owns it.
▎
▎ Heads-up:
▎ - **MLX90640 single-sheet stays single-sheet**: it has no
▎   `subsystem` partitioning the partitioner could meaningfully use as
▎   sheet boundaries (all 14 subsystems are tightly coupled). The
▎   partitioner's pack-threshold should keep them together; if it tries
▎   to split, the threshold needs tuning, not the partitioner.
▎ - **solar_charger uses globals exclusively**: don't auto-promote
▎   them to hierarchical on re-emit. R0 `net_style: "global"` per-net
▎   honored; default `auto` heuristic should pick global for nets
▎   spanning ≥2 sheets in this design.
▎ - **K6 (subsystem overlap with author edits) gets exercised**: when
▎   author has hand-positioned parts that don't match the partitioner's
▎   choice, honor author positions (lockfile + `honor_spec_positions=True`
▎   path) and accept some overlap.
▎ - **Pivot triggers** from `phase_4c_phasing.md`: if R0 design grows
▎   flags we didn't anticipate (per-sheet override, auto-promote
▎   thresholds), pause and rev `phase_4c_intent_scope.md` before continuing.

---

## Companion files referenced

- `design/phase_4c_intent_scope.md` (`703b3eb`) — primitive inventory + R1..R20.
- `design/phase_4c_phasing.md` (`30da962`) — testbed-driven rollout plan.
- `design/phase_4c_known_issues.md` (`d56bf84`) — open K1/K2/K6/K7/K8/K9/K10.
- `design/phase_4c_1a_baseline.md` + `phase_4c_1a_first_pass.md` — surface
  reports from prior session.
- `references/README.md` test matrix — solar_charger is the mid testbed
  (multi-sheet via globals); A64-OLinuXino is the high testbed (multi-
  sheet hierarchical via complex_hierarchy demo).
- `kicad_mcp/examples/phase_4c_1c/role_grammar_minimal.json` — 12-part
  canary for regression checks.
