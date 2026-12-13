# Next-session kickoff prompt — Phase 4c-text-4 (self-review sub-agent)

Copy the block below verbatim into the first message of the next
Claude Code session. Keep the `▎` prefixes — they render as a
callout.

This kickoff is **safe to run in parallel with the 4c-keepout
orchestration** (separate session, separate worktree if you want
isolation). The new module lives in a brand-new package
(`kicad_mcp/review/`) and only *reads* the existing emission code
— zero conflict surface.

---

▎ Context: kicad_mcp at `~/SilkRoute/kicad_mcp`,
▎ current main HEAD includes 4c-text-1/2/3 shipped and the
▎ 4c-keepout orchestration kickoffs. 344 schematic-side tests
▎ green; full suite passes. Python venv at `kicad_mcp/.venv/`.
▎ The `[extract]` extra (anthropic SDK + pydantic) is installed —
▎ it's the same pattern this slice will use.
▎
▎ Task: implement **Phase 4c-text-4 — self-review sub-agent**.
▎ Final piece of the closed-loop text-driven layout system. The
▎ agent emits a spec → builds → renders; this slice adds the
▎ **reflect** step where a sub-agent (Claude API) reads the
▎ rendered PNG + the spec + a rubric and surfaces mismatches as
▎ a structured JSON list the calling agent can act on.
▎
▎ The deferred consumer for the `consumers` field shipped in
▎ 4c-text-2 finally lands here: the rubric compares declared
▎ `NetSpec.consumers` against actual nodes and flags
▎ missing/extra connections.
▎
▎ Read in order:
▎ 1. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4c_text_2_shipped.md`
▎    — what `consumers` shipped (round-trip works; no consumer
▎    code yet — that's THIS slice).
▎ 2. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4c_text_3_shipped.md`
▎    — `low_confidence_refs` from the inference module is a natural
▎    surface for "parts the agent should double-check"; the
▎    self-review uses it.
▎ 3. `design/phase_4c_text_strategy.md` — full strategy. Pay
▎    attention to:
▎    - **§ 4c-text-4** — the implementation deliverables list
▎    - **Pattern C** — the LLM-driven self-review loop diagram
▎    - **Decision #3** — three-tier strictness (per-design
▎      baseline + per-category thresholds + adaptive feedback;
▎      ship Tier 1+2; defer Tier 3)
▎    - **Tier 4 fields** in the field tables — `assumes`,
▎      `rationale_history`, `expected_topology` are the
▎      candidates this slice could ship if scope allows. **Stay
▎      minimal**: ship `assumes` only if the rubric naturally
▎      needs it; defer the rest.
▎    - **Failure modes and mitigations** — hallucinated
▎      purposes, purpose drift, verbosity inflation, cost — all
▎      relevant to scope decisions
▎ 4. `design/phase_4c_intent_scope.md` §R21 — the agent-readable
▎    purpose round-trip is the input feature for self-review.
▎    `describe_part` / `describe_net` are your read-path helpers.
▎
▎ Then read these to understand the existing plumbing:
▎ - `kicad_mcp/kicad_mcp/extraction/` — the 10b-extractor module.
▎   **Mirror its shape** for the new `kicad_mcp/review/` module:
▎   - `__init__.py` lazy-imports anthropic SDK
▎   - `models.py` — pydantic schema for the structured output
▎   - `extractor.py` (in extraction; yours would be
▎     `reviewer.py`) — the API-call orchestration
▎   - `report.py` — markdown / JSON renderers
▎   - `__main__.py` — CLI entry
▎   - Tests are mocked (no API calls in CI)
▎ - `kicad_mcp/kicad_mcp/authoring/pcb_writer.py` —
▎   `describe_part(spec, ref)` (line **847**) and
▎   `describe_circuit(spec)` (line **788**) are the rich-context
▎   read-path. The rubric prompt should consume their output.
▎ - `kicad_mcp/kicad_mcp/authoring/subsystem_inference.py` —
▎   `InferenceResult.low_confidence_refs` (the inference module
▎   already surfaces "double-check these" parts). The rubric
▎   should give those higher attention.
▎ - `kicad_mcp/kicad_mcp/cli.py` — `KiCadCli.export_bom` (around
▎   line 328) shows the pattern of post-processing CLI output.
▎   The `--review` flag lands as a similar wrapper.
▎
▎ Exit this session with:
▎
▎ - **`kicad_mcp/review/` package** mirroring
▎   `kicad_mcp/extraction/`'s shape:
▎   - `__init__.py` — lazy-imports + public API
▎   - `models.py` — pydantic schema for `Mismatch`, `ReviewResult`,
▎     etc.
▎   - `reviewer.py` — the API-call orchestration; takes a project
▎     path + rubric prompt, returns `ReviewResult`
▎   - `rubric.py` — the prompt template (Decision #3 Tier 1 baseline)
▎   - `report.py` — JSON + markdown renderers
▎   - `__main__.py` — CLI entry: `python -m kicad_mcp.review <project>`
▎
▎ - **`Mismatch` pydantic model** with these fields:
▎   - `category: Literal["connectivity_violation", "placement_critical",
▎     "placement_cosmetic", "purpose_drift", "style_drift"]` — Decision
▎     #3 categories
▎   - `severity: Literal["error", "warning", "info"]` — derived from
▎     category per the strictness map
▎   - `confidence: float` — 0.0 to 1.0; the sub-agent's confidence in
▎     the mismatch
▎   - `subject: str` — ref or net name being reviewed
▎   - `claim: str` — what the spec / purpose says
▎   - `observed: str` — what the rendered output / nodes actually show
▎   - `recommendation: Optional[str]` — what the calling agent should
▎     change (e.g. "add R12 to net SDA's consumers list")
▎
▎ - **`ReviewResult` pydantic model** wrapping `mismatches: list[Mismatch]`
▎   plus `_meta` (project path, model used, token cost, rubric version).
▎
▎ - **`self_review(project_path, *, model=DEFAULT_MODEL,
▎   strictness="medium", rubric_version="v1") -> ReviewResult`**
▎   in `reviewer.py`. Algorithm:
▎   1. Extract the spec from `<project_path>/<name>.kicad_sch`
▎      via `extract_spec` (or `extract_multi_sheet_spec` for
▎      hierarchical projects).
▎   2. Load the rendered PNG (must already exist at
▎      `<project_path>/<name>.png` — call `render_schematic` if
▎      missing).
▎   3. Build the rubric input: spec JSON + PNG (base64) +
▎      rubric prompt template + strictness threshold.
▎   4. Call Claude API with the rubric. Use the same lazy-import
▎      pattern as `extraction/extractor.py`.
▎   5. Parse the response into `list[Mismatch]`. Filter by
▎     `confidence >= category_threshold[mismatch.category]`
▎      per Decision #3 Tier 2.
▎   6. Return `ReviewResult`.
▎
▎ - **Rubric prompt template** (`rubric.py`) — the hard part.
▎   Treat the first version as a baseline to iterate on. Cover at
▎   minimum:
▎   - **R21 purpose-vs-layout check**: for each part with `purpose`
▎     set, does the rendered position honor the claim? (E.g.
▎     "decoupling near U7" → is the cap visibly adjacent to U7?)
▎   - **R25 consumers-vs-nodes check**: for each net with
▎     `consumers` set, are all listed `<ref>/<pad>` actually nodes
▎     of the net? Are there nodes NOT listed?
▎   - **`assumes`-vs-reality check** (if `assumes` field shipped
▎     this slice): for each part with `assumes`, does the
▎     assumption hold?
▎   - **Connectivity sanity**: are the renderable wires present
▎     for every net? Any obvious disconnections?
▎   - **Placement legibility**: subjective — does the layout look
▎     reasonable at the project's `review_strictness` level?
▎
▎ - **`PartSpec.assumes: Optional[str]`** field IF (and only if)
▎   the rubric naturally needs it. If you can build a useful
▎   rubric without `assumes`, defer it. The `consumers` field
▎   already provides one consumer-vs-actuals comparison; that
▎   alone justifies the slice.
▎
▎ - **CLI entry**: `python -m kicad_mcp.review <project_path>`
▎   prints the markdown report to stdout, optionally writes JSON
▎   to `--out review.json`.
▎
▎ - **Wire into `KiCadCli`**: add `KiCadCli.review(project_path,
▎   *, ...) -> CliResult` mirroring the existing CLI methods.
▎   Lazy-imports kicad_mcp.review.
▎
▎ - **Three-tier strictness** (Decision #3):
▎   - Tier 1 — `ProjectSpec.review_strictness: "low"|"medium"|"high"`,
▎     default `"medium"`. Maps to a base confidence threshold
▎     (low: 0.85, medium: 0.70, high: 0.55). Add the field to
▎     pcb_writer's spec models.
▎   - Tier 2 — per-category thresholds:
▎     ```python
▎     CATEGORY_THRESHOLDS = {
▎         "connectivity_violation": 0.0,    # always act
▎         "placement_critical": -0.10,      # base - 0.10
▎         "placement_cosmetic": +0.20,      # base + 0.20
▎         "purpose_drift": +0.10,
▎         "style_drift": +0.25,
▎     }
▎     # final_threshold = clamp(base + offset, 0.0, 1.0)
▎     ```
▎   - **Tier 3 (adaptive feedback) — DEFER per the strategy
▎     doc.** Don't ship without logged data to tune against.
▎
▎ - **Tests** in `kicad_mcp/tests/test_review.py`:
▎   - All API calls **MOCKED** — same pattern as
▎     `tests/test_extraction.py`. No live API in CI.
▎   - `test_consumers_mismatch_detected` — spec with `consumers:
▎     ["R1/1"]` but the actual net only has `R2/1`; mock the API
▎     to return a `connectivity_violation` Mismatch; assert it's
▎     surfaced.
▎   - `test_purpose_layout_drift_detected` — spec with `purpose:
▎     "decoupling near U7"`, mock API returns `placement_critical`
▎     Mismatch; assert filtered correctly at medium strictness.
▎   - `test_low_strictness_filters_minor_mismatches` — same input,
▎     `review_strictness="low"`; cosmetic mismatches dropped.
▎   - `test_high_strictness_surfaces_minor_mismatches` — same
▎     input, `review_strictness="high"`; cosmetic mismatches
▎     surface.
▎   - `test_low_confidence_refs_get_extra_attention` — spec with
▎     a part in inference's `low_confidence_refs`; assert the
▎     rubric prompt includes the flag in the per-part section.
▎   - `test_review_result_round_trips_to_json_and_markdown` —
▎     mock a `ReviewResult` with 3 mismatches; render both
▎     formats; assert structure.
▎   - `test_anthropic_extra_not_installed_raises_clearly` —
▎     monkeypatch the import; assert ImportError with remediation
▎     message.
▎
▎ - **Live-API benchmark** (similar to phase_10b's
▎   `test_phase_10b_corpus.py`): `tests/test_review_corpus.py`
▎   that runs against solar_charger's `extracted_with_purposes.json`
▎   when ANTHROPIC_API_KEY is set; **skips otherwise**. Goal: a
▎   sample report at `tests/datasets/phase_4c_text_4/review_sample.md`
▎   showing what the sub-agent surfaces on a real corpus. Don't
▎   gate the slice on this — first version of the rubric is a
▎   baseline to iterate on (per the strategy doc).
▎
▎ - **Surface report** at
▎   `renders/phase_4c_text_4/surface_report.md` covering: what the
▎   rubric catches on solar_charger, false-positive rate,
▎   token-cost estimate per project size, three-tier strictness
▎   behavior on a representative spec.
▎
▎ Don't touch:
▎ - `_place_parts` — the keepout orchestration (in flight in a
▎   separate session) is editing this. Stay clear.
▎ - `build_sch` emission tail — keepout-4 subagent edits this.
▎ - `kicad_mcp/authoring/subsystem_inference.py` — read but
▎   don't edit.
▎ - The `extraction` module — model your shape after it; don't
▎   edit it.
▎ - `kicad_mcp/authoring/pcb_writer.py` UNLESS adding the
▎   `review_strictness` and `assumes` fields. Both edits are
▎   small and local; preserve every other field.
▎ - The placement / layout pipeline at all — self-review
▎   *observes* the output; doesn't change the placer.
▎
▎ Heads-up:
▎
▎ - **Rubric quality is the actual hard part**. The plumbing
▎   (pydantic models, API call, tests) is mechanical and
▎   parallels 10b-extractor. The rubric prompt is iterative —
▎   the first version will surface obvious things (missing
▎   consumers, purpose-layout-drift on big mismatches) and miss
▎   subtle ones (purpose-drift where the prose is technically
▎   correct but no longer load-bearing). That's fine for a
▎   baseline. **Don't burn the slice trying to perfect the
▎   rubric** — ship a working baseline, document what it misses
▎   in the surface report, leave rubric refinement for follow-up.
▎
▎ - **PNG context can be expensive.** Claude API charges per
▎   token; PNGs at 120 DPI for an A3 schematic are ~150-300 KB
▎   base64-encoded. Token cost grows fast on multi-sheet
▎   projects. The rubric prompt should encourage the sub-agent
▎   to focus on flagged refs (low-confidence + parts with
▎   `purpose` set) rather than scanning every part. Surface
▎   token cost in the surface report so future tuning has data.
▎
▎ - **Decision #3 Tier 3 (adaptive feedback) is DEFERRED** —
▎   don't try to ship the calibration JSON file or the
▎   per-category-threshold-adjustment logic. The strategy doc
▎   explicitly says "defer Tier 3 until logged data exists." A
▎   first version of self-review is the data source for the
▎   eventual Tier 3 work.
▎
▎ - **Mismatch categorization is the rubric's responsibility,
▎   not the post-processor's.** The sub-agent emits both the
▎   mismatch text AND its category. The post-processor just
▎   filters by category-specific threshold. If the sub-agent
▎   miscategorizes, the threshold filter is wrong — but that's
▎   a rubric bug to fix in v2, not a categorizer bug.
▎
▎ - **Solar_charger isn't yet 4c-keepout-improved** — the
▎   keepout orchestration is in flight in another session. Your
▎   self-review baseline numbers will be against the cramped
▎   pre-keepout render. That's fine — re-running self-review
▎   after keepout lands is one of the immediate uses of this
▎   slice. Captures a comparable before/after metric for free.
▎
▎ - **The `consumers` field's "what's missing" check**: the spec
▎   declares some consumers; the actual net has nodes; compare.
▎   This is purely structural (no LLM needed); the rubric should
▎   surface it as `connectivity_violation` (severity=error) WITH
▎   `confidence=1.0` — it's deterministic. Likewise for the
▎   `Driver` field. Use the LLM ONLY for fuzzy claims like
▎   "decoupling near U7" → "is the cap visibly adjacent?".
▎
▎ - **Three-tier strictness vs. agentic loop**: the strategy
▎   doc envisions agents picking strictness based on project
▎   intent ("low-power IoT prototype" → low; "automotive ECU"
▎   → high). For v1, just respect the explicit
▎   `ProjectSpec.review_strictness` value; agent-driven choice
▎   is a 4c-text-4-followup layer.

---

## Companion files referenced

- `design/phase_4c_text_strategy.md` (commit `dac3795`) —
  strategy + Decisions #1-#6, especially #3 for strictness.
- `design/phase_4c_intent_scope.md` — R21 (purpose), R25
  (consumers/driver) details.
- `kicad_mcp/kicad_mcp/extraction/` — model package; mirror its
  shape for the new `kicad_mcp/review/` package.
- `kicad_mcp/kicad_mcp/authoring/pcb_writer.py` —
  `describe_part`, `describe_net`, `describe_circuit` are your
  read-path; potential `review_strictness` / `assumes` field
  additions live here.
- `kicad_mcp/kicad_mcp/authoring/subsystem_inference.py` —
  `InferenceResult.low_confidence_refs` for the rubric's
  attention-direction signal.
- `kicad_mcp/kicad_mcp/cli.py` — `KiCadCli` is where
  `review(...)` lands.
- `kicad_mcp/tests/test_extraction.py` — mocked-API test
  pattern reference.
- `solar_charger/extracted_with_purposes.json` — annotated
  corpus to use for the live-API benchmark.
- `renders/phase_4c_text_4/` — new render directory; surface
  report + sample review output go here.
