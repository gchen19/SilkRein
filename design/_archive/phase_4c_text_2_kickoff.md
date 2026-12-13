# Next-session kickoff prompt — Phase 4c-text-2

Copy the block below verbatim into the first message of the next Claude
Code session. Keep the `▎` prefixes — they render as a callout.

---

▎ Context: kicad_mcp at `~/SilkRoute/kicad_mcp`,
▎ current main HEAD will be the 4c-text-1 close commit (R22
▎ placement_hint regex parser shipped in this repo's last session;
▎ surface report at `renders/phase_4c_text_1/surface_report.md`,
▎ memory at `~/.claude/projects/-Users-user-SilkRoute/memory/
▎ project_phase_4c_text_1_shipped.md`). 316 schematic-side tests
▎ green; full suite passes. Python venv at `kicad_mcp/.venv/`.
▎
▎ Task: implement **Phase 4c-text-2 — driver/consumers + criticality
▎ + length_class + MCP_* BOM stripper**. This is the second slice of
▎ the closed-loop text-driven layout system. R22 (4c-text-1) gave
▎ the agent structured prose for *placement*; this slice adds the
▎ structured prose for *electrical role* (driver/consumers),
▎ *priority* (criticality), and *PCB constraints* (length_class), and
▎ closes the BOM-stripping loose end so `MCP_*` props don't leak to
▎ vendors.
▎
▎ Read in order:
▎ 1. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4c_text_1_shipped.md`
▎    — what R22 shipped, including the `MCP_*` prefix convention,
▎    `_validate_text_field` plumbing, `PlacementConstraint` dataclass,
▎    parser-on-both at 1.0×/0.5×, hard-clamp post-K11/K13/K15 pass.
▎    Decisions #1, #4, #5, #6 from the strategy doc are now load-
▎    bearing — re-read them before adding new fields that share the
▎    same plumbing.
▎ 2. `design/phase_4c_text_strategy.md` — full strategy doc. Pay
▎    attention to:
▎    - **Tier 2** (`PartSpec.criticality`, `NetSpec.length_class`)
▎    - **Tier 3** driver/consumers fields (the part this slice cares
▎      about; Tier 3 alternates / design_intent are NOT in scope)
▎    - **§4c-text-2 phase definition** (the explicit deliverable
▎      list) — that's the target shape
▎    - **Locked Decisions #4 + #5** — both new fields ride on the
▎      same `MCP_` prefix convention as `MCP_PlacementHint`
▎ 3. `design/phase_4c_intent_scope.md` §R8 — the existing direction-
▎    inference work (4c-3b) leaves "explicit driver wins over shape
▎    inference" as a deferred upgrade. This slice closes that gap by
▎    feeding `NetSpec.driver` into the R8 emit path.
▎ 4. `renders/phase_4c_text_1/surface_report.md` §"Suggested next
▎    slice (4c-text-2)" — has the four-item deliverable list this
▎    kickoff expands.
▎
▎ Then read these to understand the existing plumbing 4c-text-2 builds on:
▎ - `kicad_mcp/kicad_mcp/authoring/pcb_writer.py` —
▎   `PartSpec`/`NetSpec` definitions, `_validate_text_field`,
▎   `PURPOSE_TEXT_SOFT_LIMIT/HARD_LIMIT`, `parse_spec`. New fields
▎   land here in the same shape as `placement_hint` / `show_purpose`.
▎ - `kicad_mcp/kicad_mcp/authoring/sch_writer.py` —
▎   `_emit_custom_properties` (extra `MCP_*` reserved keys), R8 emit
▎   path for `hierarchical_label` shape (search for
▎   `_emit_hierarchical_label` and direction inference). The
▎   force-directed placer's pinning behavior from 4c-text-1 is the
▎   model for `criticality="high"` exact-coord pinning.
▎ - `kicad_mcp/kicad_mcp/authoring/sch_extractor.py` — `extract_parts`
▎   round-trip for `MCP_PlacementHint` is the template for
▎   `MCP_Criticality`; `extract_nets` for `LengthClass` /
▎   `Driver` / `Consumers`.
▎ - `kicad_mcp/kicad_mcp/cli.py` — `export_bom` at line 289 is a
▎   thin wrapper over `kicad-cli sch export bom`. The `MCP_*` BOM
▎   stripper post-processes the CSV after kicad-cli writes it.
▎
▎ Exit this session with:
▎
▎ - **`PartSpec.criticality: Optional[Literal["high", "medium", "low"]]`**
▎   field. Soft-cap validation N/A (it's an enum, not free prose).
▎   Round-trip via `(property "MCP_Criticality" "<value>")` (hidden,
▎   stripped from BOM via the prefix). When set to `"high"`, the
▎   placer treats the part's `at_mm` as a pin (like
▎   `pinned_positions`) — exact coordinate authority. `"medium"`
▎   tightens the FR weight on the part's edges (multiplier 1.5×);
▎   `"low"` is a no-op (just BOM/agent metadata).
▎
▎ - **`NetSpec.length_class: Optional[Literal["short", "matched",
▎   "long_ok"]]`** field. Round-trip via `(property "LengthClass"
▎   "<value>")` — **no `MCP_` prefix**, since this IS interesting to
▎   the manufacturer / human reviewer (clock signals, diff pairs).
▎   Carrier: a `(netclass_flag "<class>" …)` primitive on a wire
▎   endpoint of every length-classed net. R12 in the rules table is
▎   currently deferred; this slice unblocks it.
▎
▎ - **`NetSpec.driver: Optional[str]`** + **`NetSpec.consumers:
▎   Optional[list[str]]`** fields. Each driver / consumer entry is
▎   `"<ref>/<pad>"` (e.g., `"U1/3"`); validate that the ref+pad
▎   combo exists in the net's nodes during `parse_spec`. Round-trip
▎   via `(property "Driver" "U1/3")` and `(property "Consumers"
▎   "U2/4,U3/1")` on the **first label endpoint** for the net (or
▎   the `hierarchical_label` / `global_label` for cross-sheet
▎   nets). Like `LengthClass`, **no `MCP_` prefix** — connectivity
▎   intent is reviewable by humans.
▎
▎ - **R8 direction-inference upgrade**: when a net carries an
▎   explicit `driver`, the `hierarchical_label` shape on the
▎   driver's home sheet is forced to `output` and on every other
▎   participating sheet to `input`. Overrides the existing
▎   bidirectional-default heuristic (which is what 4c-3b shipped
▎   for direction-less nets). Test: a 2-sheet spec with `driver:
▎   "U_MCU/12"` produces `output` on the MCU sheet and `input` on
▎   the sensor sheet.
▎
▎ - **`MCP_*` BOM stripper**: post-process `export_bom`'s CSV
▎   output to drop any column whose header starts with `MCP_`.
▎   Implementation: ~20 lines in `cli.py::export_bom` (or a
▎   helper); after `kicad-cli sch export bom` writes the CSV,
▎   re-read it, drop matching columns, re-write. Test: emit a spec
▎   with `placement_hint` + `criticality="high"` set, run
▎   `export_bom`, confirm the CSV has no `MCP_PlacementHint` /
▎   `MCP_Criticality` columns but `Purpose` / `LengthClass` /
▎   `Driver` / `Consumers` survive.
▎
▎ - **Wiring into placement**: `criticality="high"` injects the
▎   part's `at_mm` into `_place_parts`'s `pinned_positions` dict
▎   (the existing exact-coord pin path). `criticality="medium"`
▎   multiplies the part's attractive-edge weights by 1.5× in the
▎   FR loop (build the multiplier into the soft-constraint pass
▎   from 4c-text-1, not as a separate code path).
▎
▎ - **Validation in parse_spec**:
▎   - `criticality` ∈ `{"high", "medium", "low", None}`; raise on
▎     unknown.
▎   - `length_class` ∈ `{"short", "matched", "long_ok", None}`;
▎     raise on unknown.
▎   - `driver` shape: `"<ref>/<pad>"`; both must exist in the
▎     net's `nodes`. Raise on mismatch (typos that don't validate
▎     cause silent confusion downstream).
▎   - `consumers`: list of `"<ref>/<pad>"` strings; same validation.
▎
▎ - **Tests** in `tests/test_phase_4c_text_2.py` (new file, mirrors
▎   `test_placement_hint.py` shape):
▎   1. `criticality="high"` pins the part's `at_mm` exactly
▎      through `_place_parts` (within ± grid).
▎   2. `criticality="medium"` measurably tightens the part's
▎      edges (compare neighbor distance vs. baseline `low` /
▎      `None`).
▎   3. `length_class="short"` round-trips as both
▎      `(property "LengthClass" "short")` AND a
▎      `(netclass_flag "short" …)` on the net's first wire.
▎   4. `driver: "U1/3"` round-trips as `(property "Driver"
▎      "U1/3")` on the first label endpoint; `extract_spec`
▎      restores it.
▎   5. `consumers: ["U2/4", "U3/1"]` round-trips as
▎      `(property "Consumers" "U2/4,U3/1")`; round-trip preserves
▎      list ordering.
▎   6. Invalid `driver: "U99/3"` (ref not in nodes) raises
▎      `ValueError` from `parse_spec`.
▎   7. R8 upgrade: 2-sheet spec with `driver: "U1/3"` produces
▎      `output` on U1's sheet and `input` on the consumer sheet
▎      (verifiable by grep on the emitted `.kicad_sch`).
▎   8. BOM stripper: spec with `placement_hint` +
▎     `criticality="high"` emitted; `export_bom` CSV has no
▎      `MCP_*` columns; `LengthClass` / `Driver` / `Consumers` /
▎      `Purpose` columns survive.
▎   9. Cap-violation N/A (these aren't free prose). But add a
▎      single **enum-typo** test for each new enum field to
▎      catch regressions.
▎
▎ - **Update R-rules table** in `phase_4c_intent_scope.md`:
▎   - R23: `PartSpec.criticality` → high pins `at_mm`, medium
▎     boosts FR edges, low is metadata-only. Round-trips as
▎     `MCP_Criticality`.
▎   - R24: `NetSpec.length_class` → emit `LengthClass` property
▎     + `(netclass_flag …)` per net. Closes R12's deferred status.
▎   - R25: `NetSpec.driver` + `NetSpec.consumers` → emit `Driver`
▎     / `Consumers` properties on first label endpoint; force R8
▎     direction shape from explicit driver.
▎
▎ - **Surface report** at `renders/phase_4c_text_2/surface_report.md`
▎   covering: which fields surface in the BOM CSV after stripping
▎   (the human-reviewer view), R8 directional arrow renders for
▎   driver-explicit nets, length_class propagation diff vs. R12's
▎   deferred state, criticality="high" pin behavior on a 4-part
▎   canary.
▎
▎ Don't touch:
▎ - Embedding model / subsystem inference (4c-text-3).
▎ - Self-review sub-agent (4c-text-4).
▎ - Tier 4 fields (`assumes`, `rationale_history`,
▎   `expected_topology`).
▎ - Solar_charger annotation campaign — that's a 4c-text-3
▎   prerequisite, not this slice.
▎ - The `placement_hint` parser grammar — adding `away from <ref>`
▎   or other patterns belongs in a future slice. R22 grammar is
▎   locked; this slice is purely additive.
▎
▎ Heads-up:
▎
▎ - **Driver/consumers validation conflicts with extracted specs.**
▎   The extractor doesn't currently surface a stable per-net node
▎   list with pad numbers — `extract_nets` returns nodes as
▎   `[(ref, pad)]` tuples. Re-emit of an extracted spec with
▎   `driver` set should round-trip cleanly. Verify with a
▎   round-trip test: build spec with driver → extract → re-emit
▎   → assert driver preserved.
▎
▎ - **`(netclass_flag …)` placement is finicky.** It anchors to
▎   a wire endpoint, not a label. For label-style nets (R19
▎   single-sheet), pick the first label's wire-tip endpoint. For
▎   `hierarchical_label` / `global_label` nets, anchor at the
▎   label's position. Test on a single-sheet canary first; the
▎   multi-sheet case can land in a follow-up if it's gnarly.
▎
▎ - **`criticality="high"` pinning interacts with
▎   placement_hint hard constraints.** Order of priority (from
▎   highest to lowest): explicit `pinned_positions` from lock /
▎   `honor_spec_positions` → `criticality="high"` pin →
▎   `placement_hint` hard cue → role-driven seed → FR
▎   convergence. Document this in `_place_parts` and add a test
▎   that a `criticality="high"` part with `at_mm=(150, 100)` AND
▎   `placement_hint="top edge"` lands at (150, 100) — pin wins.
▎
▎ - **R8 driver inference order**: explicit `NetSpec.direction`
▎   (4c-3b) was the first override layer; explicit
▎   `NetSpec.driver` (this slice) sits above it. `direction:
▎   "out"` without `driver` still works (back-compat); `driver`
▎   set without `direction` infers `direction="out"` for the
▎   driver's sheet. If both are set and they conflict (driver on
▎   sheet A but direction="in" on sheet A), `driver` wins and we
▎   warn.
▎
▎ - **BOM stripper edge cases**: kicad-cli's BOM template may
▎   not surface custom properties at all unless `--fields` is
▎   passed. The existing 4c-annotate test
▎   `test_purpose_property_exports_via_kicad_cli_bom` works
▎   around this by checking only that the CSV is non-empty.
▎   For the BOM stripper, you may need to invoke kicad-cli with
▎   `--fields Reference,Value,Footprint,Purpose,LengthClass,
▎   Driver,Consumers,MCP_PlacementHint,MCP_Criticality` to force
▎   the columns to appear, then strip. Investigate
▎   `kicad-cli sch export bom --help` first.
▎
▎ - **Pivot trigger**: if `(netclass_flag …)` integration with
▎   PCB autoroute proves invasive (Phase 5/6), defer R12/R24
▎   netclass_flag emission to Phase 6c (PCB constraint
▎   integration), keep R24 as `LengthClass` property only.
▎   Document in the surface report.

---

## Companion files referenced

- `design/phase_4c_text_strategy.md` — Tier 2/3 field definitions;
  Decisions #4 + #5 carry over from 4c-text-1.
- `design/phase_4c_intent_scope.md` — R8 direction inference
  (4c-3b shipped, deferred upgrade); R12 netclass_flag (deferred to
  Phase 6c); R23/R24/R25 land here at slice close.
- `design/phase_4c_known_issues.md` — open K6/K8/K20 not blocked by
  this slice; verify nothing new gets surfaced.
- `kicad_mcp/kicad_mcp/authoring/pcb_writer.py` — spec models +
  `parse_spec` validation; new field validation lands here.
- `kicad_mcp/kicad_mcp/authoring/sch_writer.py` —
  `_emit_custom_properties` (~line 1340) for new `MCP_*` keys;
  `_emit_hierarchical_label` for R8 driver-aware shape; new
  `_emit_netclass_flag` helper for R24.
- `kicad_mcp/kicad_mcp/authoring/sch_extractor.py` — `extract_parts`
  for `MCP_Criticality`; `extract_nets` for `LengthClass` / `Driver`
  / `Consumers`.
- `kicad_mcp/kicad_mcp/cli.py` — `export_bom` at line 289 gets the
  `MCP_*` strip post-processor.
- `kicad_mcp/tests/test_phase_4c_text_2.py` — new test file (mirror
  `test_placement_hint.py` shape).
- `renders/phase_4c_text_2/` — new render directory; surface report
  + per-canary PNGs go here.
