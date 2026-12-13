# Next-session kickoff prompt — Phase 4c-text-1

Copy the block below verbatim into the first message of the next Claude
Code session. Keep the `▎` prefixes — they render as a callout.

---

▎ Context: kicad_mcp at `~/SilkRoute/kicad_mcp`, current
▎ main HEAD is `3a06f85` (commit: "4c-text strategy: lock the six open
▎ questions"). 329 schematic-side tests green; full suite passes. Python
▎ venv at `kicad_mcp/.venv/`.
▎
▎ Task: implement **Phase 4c-text-1 — placement_hint regex parser**.
▎ This is the smallest concrete step that makes the agent's prose
▎ generative rather than passive — purpose strings start influencing
▎ where parts land on the page. The strategy doc locks the design;
▎ this slice executes Pattern A (regex-driven structured cue extraction)
▎ from `design/phase_4c_text_strategy.md`.
▎
▎ Read in order:
▎ 1. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4c_annotate_shipped.md`
▎    — what R21 (PartSpec.purpose / NetSpec.purpose) shipped in
▎    `bc00235`. The placement_hint field rides on the same custom-
▎    property plumbing.
▎ 2. `design/phase_4c_text_strategy.md` — full strategy. Pay attention
▎    to:
▎    - **Locked Decisions Summary** table (six locked decisions).
▎    - §4c-text-1 phase definition (the explicit deliverable list).
▎    - The "Pattern A" regex grammar table — that's the parser's
▎      target output.
▎ 3. `design/phase_4c_intent_scope.md` §R7/R16/R21 — custom-property
▎    plumbing in `_emit_custom_properties`. R22 (placement_hint
▎    parsing) gets added to the rules table at the close of this slice.
▎ 4. `design/phase_4c_known_issues.md` — K6/K8/K20 still open; K20
▎    (categorizer collapses without roles) is the spiritual cousin of
▎    this slice — text-driven cues should help close it eventually.
▎
▎ Then read these to understand the existing plumbing 4c-text-1 builds on:
▎ - `kicad_mcp/kicad_mcp/authoring/pcb_writer.py` — `PartSpec.purpose`
▎   field + `parse_spec` validation. New `placement_hint` field follows
▎   the same shape. Soft-cap validator (200 char warn / 500 char reject)
▎   applies to BOTH `purpose` and `placement_hint`.
▎ - `kicad_mcp/kicad_mcp/authoring/sch_writer.py` —
▎   `_emit_custom_properties` already handles reserved keys. Add
▎   `MCP_PlacementHint` to that function. Search marker for the
▎   force-directed placer: `_place_parts`, around line 500.
▎ - `kicad_mcp/kicad_mcp/authoring/sch_extractor.py` — `extract_parts`
▎   already round-trips Purpose/Role/Subsystem. Add `MCP_PlacementHint`
▎   round-trip there.
▎
▎ Exit this session with:
▎ - **`PartSpec.placement_hint: Optional[str]`** field shipped. Round-
▎   trips via `(property "MCP_PlacementHint" "<text>")` on the symbol;
▎   hidden by default via `(hide yes)` (Decision #4); stripped from
▎   BOM via the `MCP_*` prefix convention (Decision #5). The BOM
▎   stripping itself is out of scope for this slice — just establish
▎   the prefix; the post-processor lands in 4c-text-2 alongside the
▎   other `MCP_*` fields.
▎ - **Soft-cap validator** in `parse_spec`: warn (via `warnings.warn`)
▎   above 200 chars on `purpose` or `placement_hint`; raise
▎   `ValueError` above 500. Validator applies to BOTH fields per
▎   Decision #1.
▎ - **`_parse_placement_hint(text: str, refs: set[str], pads: dict[str, set[str]])`** helper.
▎   Returns `list[PlacementConstraint]` from a small grammar:
▎   - `near (\w+)` → attractive edge to `<ref>` centroid, weight 0.8
▎   - `within (\d+(?:\.\d+)?) ?mm of (\w+)(?:\s+pad\s+(\w+))?` →
▎     attractive edge with distance penalty above N mm; if pad
▎     specified, anchor to that pad's world coord
▎   - `top edge` / `bottom edge` → fixed-Y constraint at sheet
▎     top/bottom + 10% margin
▎   - `avoid right side` / `avoid left side` → forbidden region
▎     constraint (x > sheet_w * 0.7 or x < sheet_w * 0.3)
▎   - `adjacent to (\w+)(?:\s+pad\s+(\w+))?` → snap to ±2 mm of
▎     pad coord (or part centroid if pad omitted)
▎   The helper is pure — takes text + the universe of legal refs/pads,
▎   returns constraints. No file I/O, no placer state.
▎ - **Parser-on-both** (Decision #6): the helper is invoked on BOTH
▎   `placement_hint` (full weight) and `purpose` (half weight) for each
▎   part. Cues extracted from `purpose` strings get the same constraint
▎   types but with `weight *= 0.5`. The agent gets the structured
▎   channel for precision and the natural-prose channel as fallback.
▎ - **Wiring into `_place_parts`**:
▎   - Soft constraints (`near`, `within`) become extra attractive
▎     edges in the existing force-directed pass. Edge weight is the
▎     constraint's weight; targets the centroid (or pad coord) of
▎     the referenced part.
▎   - Hard constraints (`top edge`, `bottom edge`, `avoid …`,
▎     `adjacent to … pad …`) become per-part position pinning or
▎     forbidden-region clamps applied AFTER force-directed
▎     convergence (mirroring how K11 / K13 / K14 / K15 staged their
▎     placement passes). Don't fight the placer mid-iteration.
▎ - **Tests** in `tests/test_authoring_hierarchical.py` (or new
▎   `test_placement_hint.py`):
▎   1. `near U7` on a 4-part canary lands the hinted part within ±5 mm
▎      of U7's centroid.
▎   2. `top edge` lands a part in the top 10% of the sheet bbox.
▎   3. `avoid right side` keeps the part out of the right 30% of the
▎      sheet.
▎   4. `within 2 mm of U3 pad 1` snaps to U3 pad 1's world coord.
▎   5. `adjacent to U7 pad 5` lands within ±2 mm of U7 pad 5.
▎   6. **Parser-on-both**: a part with `purpose: "decoupling near U7"`
▎      and no explicit placement_hint still ends up near U7 (half
▎      weight, but on a small fixture the placer still respects it).
▎   7. **Cap-violation**: `placement_hint` of 600 chars raises
▎      `ValueError` from `parse_spec`. 250-char string warns but
▎      doesn't reject.
▎   8. **Round-trip**: emit a part with placement_hint, extract,
▎      re-emit; placement_hint preserved verbatim.
▎ - **Net-purpose retrofit** (Decision #4): the existing R21
▎   `(text "Purpose: <name>: ..." …)` emission gets `(hide yes)` added
▎   to its `(effects …)` block. Add a new `NetSpec.show_purpose: bool
▎   = False` opt-in field that, when True, drops the `(hide yes)`.
▎   Test: rendered PNG of the existing `_PURPOSE_SPEC` canary no
▎   longer shows the prose; setting `show_purpose=True` brings it back.
▎ - **Update R-rules table** in `phase_4c_intent_scope.md`: add R22
▎   (placement_hint regex parser → soft + hard placement constraints).
▎ - **Surface report** at `renders/phase_4c_text_1/surface_report.md`
▎   covering: which patterns fire most often on a manually-annotated
▎   solar_charger spec, false-positive rate from purpose-string
▎   parsing, any constraint types that should be added or dropped.
▎
▎ Don't touch:
▎ - Embedding model / subsystem inference (4c-text-3).
▎ - Self-review sub-agent (4c-text-4).
▎ - `criticality`, `length_class`, `driver`, `consumers` fields
▎   (4c-text-2).
▎ - BOM post-processor for `MCP_*` stripping — defer to 4c-text-2
▎   when the next batch of `MCP_*` fields lands.
▎ - The within-sheet rule engine (R1..R7, R10) — placement_hint
▎   layers on top of role-driven placement, not in place of it.
▎
▎ Heads-up:
▎ - **Constraint conflict resolution.** A part might have both `role:
▎   decoupling` (which K11 snaps to a consumer pin) AND `placement_hint:
▎   "top edge"`. **Hard placement_hint constraints win** — they're
▎   explicit author intent. Document this priority in
▎   `_parse_placement_hint`'s docstring. Soft constraints just add to
▎   the force-directed mix; conflicts there resolve naturally via the
▎   weighted sum.
▎ - **Parser stability matters more than coverage.** Better to handle 5
▎   patterns reliably than 15 patterns flakily. The grammar table in
▎   the strategy doc is the canonical list — don't add new patterns
▎   without updating that table first.
▎ - **The `near U7` ambiguity case** (Decision #6 details): a sentence
▎   like *"This part is similar to the one near U7 in the prior
▎   revision"* will incorrectly extract `near U7` as a directive. The
▎   half-weight on purpose-derived cues mitigates it (the wrong cue
▎   doesn't dominate); explicit placement_hint is the escape hatch.
▎   Don't try to disambiguate via NLP — just trust the half-weight.
▎ - **K20 connection.** This slice doesn't fix K20 (categorizer
▎   collapsing without roles), but it's the first piece of
▎   infrastructure that makes K20 fixable — the categorizer can later
▎   read `placement_hint: "compute sheet"` strings as another category
▎   signal alongside role. Note this in the surface report.
▎ - **Pivot triggers** (per `phase_4c_text_strategy.md`): if regex
▎   extraction hits >25% false-positive rate on real designs, pause
▎   and rev the strategy doc — the parser-on-both decision (#6) might
▎   need to flip back to parser-on-explicit-only. Surface the rate in
▎   the report regardless.

---

## Companion files referenced

- `design/phase_4c_text_strategy.md` (`3a06f85`) — strategy + locked
  decisions for the closed-loop text layer. §4c-text-1 phase
  definition is the deliverable spec; "Locked Decisions Summary"
  table is the constraint set.
- `design/phase_4c_intent_scope.md` — R1..R21 rules table; R22
  (placement_hint parser) lands here at slice close.
- `design/phase_4c_known_issues.md` — K6/K8/K10/K16-K20 open; K20 is
  the spiritual cousin of this slice.
- `kicad_mcp/kicad_mcp/authoring/pcb_writer.py` — spec models +
  `parse_spec`. Soft-cap validator lands here.
- `kicad_mcp/kicad_mcp/authoring/sch_writer.py` —
  `_emit_custom_properties` (line ~1340) + `_place_parts`
  (line ~500). Constraint wiring lands in the latter.
- `kicad_mcp/kicad_mcp/authoring/sch_extractor.py` — `extract_parts`
  (line ~145). Round-trip MCP_PlacementHint here.
- `kicad_mcp/tests/test_authoring_hierarchical.py` — `_PURPOSE_SPEC`
  canary already exists and serves as the base fixture for new
  placement-hint tests.
- `renders/phase_4c_text_1/` — new render directory; surface report
  + per-canary PNGs go here.
