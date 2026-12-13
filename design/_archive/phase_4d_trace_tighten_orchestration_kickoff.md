# Next-session kickoff prompt — Phase 4d-trace-tighten orchestration

Copy the block below verbatim into the first message of the next
Claude Code session. Keep the `▎` prefixes — they render as a
callout.

The session orchestrates **5 subagents (one solo + two parallel
groups) scheduled across 3 rounds** to land Phase 4d-trace-tighten
sub-phases 1 → 2+3 → 4 → 5 → 6 in dependency order.

---

▎ Context: kicad_mcp at `~/SilkRoute/kicad_mcp`,
▎ `phase_4d_trace_tighten_strategy.md` shipped; trace-solver
▎ pipeline (4d-trace-1..5) shipped on main; use_trace_solver flag
▎ plumbed through build_project + build_via_pmars (commit
▎ `f73c748`). 541 tests pass. Python venv at `kicad_mcp/.venv/`.
▎
▎ Task: **orchestrate sequential + parallel implementation** of
▎ five Phase 4d-trace-tighten sub-phases. Spawn + monitor +
▎ merge — do NOT write implementation code yourself.
▎
▎ ## Permission allow-list precondition
▎
▎ Verify `.claude/settings.local.json` contains:
▎ ```
▎ "Edit(~/SilkRoute/.claude/worktrees/**)"
▎ "Write(~/SilkRoute/.claude/worktrees/**)"
▎ "Bash(touch:*)"
▎ "Bash(mkdir:*)"
▎ ```
▎ DO NOT spawn until verified.
▎
▎ Read in order:
▎ 1. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_solver_shipped.md`
▎    — context for the trace-solver pipeline this phase tightens.
▎ 2. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_pmars_pipeline_shipped.md`
▎    — context for the PMARS composition; tightening must
▎    preserve matched-block pinning.
▎ 3. `design/phase_4d_trace_tighten_strategy.md` — full strategy.
▎    Pay particular attention to:
▎    - **Phasing** section — six sub-phases (one deferred), what
▎      each one does
▎    - **Locked decisions** — 6 invariants every sub-phase must
▎      respect
▎    - **Recommended ordering** — 1 → 2 → 3 → 4 → 5 → 6
▎
▎ Then read each sub-kickoff brief (you'll hand each to the
▎ corresponding subagent verbatim):
▎ - `design/phase_4d_trace_tighten_1_subkickoff.md` — Round 1:
▎   degenerate-coordinate handling (solo, biggest ERC impact —
▎   replaces the originally-scoped cross-sheet stub fix after
▎   2026-04-29 investigation; see strategy doc § 4d-trace-
▎   tighten-X for the dropped slice)
▎ - `design/phase_4d_trace_tighten_2_3_subkickoff.md` — Round 2A:
▎   detour-aware elbow chooser (degenerate-coord part of this
▎   brief is now covered by Round 1 — Round 2A subagent should
▎   skip § 4d-trace-tighten-3 deliverables and ship only § 2
▎   detour-aware elbow material)
▎ - `design/phase_4d_trace_tighten_4_subkickoff.md` — Round 2B:
▎   root-sheet rail-label suppression (alone; parallel with 2+3)
▎ - `design/phase_4d_trace_tighten_5_subkickoff.md` — Round 3A:
▎   stub-on-bus shift placement (cosmetic; runs after 2+3 lands)
▎ - `design/phase_4d_trace_tighten_6_subkickoff.md` — Round 3B:
▎   label-cluster anchor spread (polish; parallel with 5)
▎
▎ ## Orchestration plan
▎
▎ ### Round 1: highest-ERC-impact slice (solo)
▎ Spawn one subagent for `phase_4d_trace_tighten_1_subkickoff.md`.
▎ Wait. Merge. Run integration check. Pin Round 1 reference
▎ render at `renders/phase_4d_trace_tighten/1_xsheet_stub/`.
▎
▎ ### Round 2: emission edge cases (parallel)
▎ Spawn TWO subagents in parallel (one Agent batch, two tool
▎ calls in one message):
▎ - 4d-trace-tighten-2+3 (sequential pair: detour elbow + deg
▎   coords) — touches `emit_wire_segments` + `solve_mst_pairs` +
▎   `decide_labels`
▎ - 4d-trace-tighten-4 (root-rail labels alone) — touches
▎   `build_multi_sheet_project` root-sheet emitter
▎ Different file surfaces; should not conflict.
▎ Wait both. Merge in order: 2+3 first (smaller diff baseline),
▎ then 4. Integration check after each.
▎
▎ ### Round 3: cosmetic polish (parallel, optional)
▎ Spawn TWO subagents in parallel:
▎ - 4d-trace-tighten-5 (stub-on-bus shift) — touches
▎   `shift_parallel_overlaps`
▎ - 4d-trace-tighten-6 (label cluster spread) — touches
▎   `decide_labels` post-pass
▎ Different file surfaces.
▎ Wait both. Merge in order: 5 first, then 6. Integration check
▎ after each.
▎
▎ Each subagent gets:
▎ - **subagent_type**: `general-purpose`
▎ - **isolation**: `"worktree"`
▎ - **prompt**: contents of the corresponding sub-kickoff brief,
▎   copied verbatim
▎ - **run_in_background**: `true`
▎
▎ ## Per-merge integration check
▎
▎ After each merge:
▎
▎ 1. Run `pytest tests/ --ignore=tests/test_phase_10b_corpus.py
▎    --ignore=tests/test_phase_10b_scorer.py -q`. Must pass.
▎ 2. Run `/tmp/pmars_solar_charger_v2.py` (the experiment script
▎    used to measure today's baseline). Track:
▎    - Sub-phase 1 (degenerate-coord): wire_dangling count
▎      (target ≤ 5, was 31), total ERC ≤ 75
▎    - Sub-phase 2 (detour elbow): collision-fallback warning
▎      count (target 0)
▎    - Sub-phase 3: (merged into sub-phase 1; skip)
▎    - Sub-phase 4: total label drop % (target ≥ 80%)
▎    - Sub-phase 5: stub-on-bus crossing count (target ≤ 50)
▎    - Sub-phase 6: label-cluster eyeball check
▎ 3. Capture renders at
▎    `renders/phase_4d_trace_tighten/<sub-phase>/`.
▎ 4. If any check fails, do not proceed.
▎
▎ ## When to commit
▎
▎ Commit after each successful merge + integration check. Six
▎ commits total (one per sub-phase). Push after the final
▎ commit.
▎
▎ ## What to do if a subagent reports failure
▎
▎ Same protocol as 4c-keepout / 4d-trace-solver orchestrations:
▎ - Don't immediately retry
▎ - Read the agent's summary + failed test output
▎ - Pre-existing-assumption failures: amend the sub-kickoff,
▎   dispatch fresh
▎ - Decision conflicts: add a row to the strategy doc's "Locked
▎   decisions" table, re-dispatch
▎ - Hard-blocked: surface to user
▎
▎ Note: SendMessage tool not available; resuming a completed
▎ agent isn't possible — only fresh dispatch.
▎
▎ ## Final integration step
▎
▎ After all five merges land:
▎
▎ 1. Re-run the full pipeline experiment from today's session
▎    (`/tmp/pmars_solar_charger_v2.py`).
▎ 2. Capture final render at
▎    `renders/phase_4d_trace_tighten/integration_final/`.
▎ 3. Update `design/phase_4d_trace_tighten_strategy.md` § Phasing:
▎    mark all six sub-phases as **shipped**.
▎ 4. Save memory at
▎    `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_shipped.md`.
▎ 5. Commit the integration edit + doc updates.
▎ 6. Push.
▎
▎ ## Don't touch
▎
▎ - The placer (`_place_parts`) — upstream.
▎ - The trace-solver pipeline modules' core algorithms — only
▎   extend them via the additions specified in each sub-kickoff.
▎ - PMARS modules — orthogonal; preserve composition by treating
▎   stitched matched-block positions as fixed obstacles.
▎ - Default-off behavior (`use_trace_solver=False`) — must stay
▎   byte-identical on every canary across every sub-phase.
▎
▎ ## Heads-up
▎
▎ - **Composition with PMARS preserved.** Matched-block pinned
▎   positions stay; tightening passes treat those as fixed
▎   obstacles. Verify via composition test after sub-phase 6.
▎ - **License attribution.** If any sub-phase ports algorithm
▎   sketches from `tscircuit/schematic-trace-solver`, add comment-
▎   attribution + extend `THIRD_PARTY_NOTICES.md`.
▎ - **Subagent context isolation.** Each subagent starts with
▎   zero knowledge; briefs are self-contained.
▎ - **Solar_charger is the canonical integration test.** The
▎   experiment script `/tmp/pmars_solar_charger_v2.py` is the
▎   reference; move into `scripts/` if you want it permanent.
▎ - **The strategy doc is the source of truth on Decision
▎   conflicts.** Edit the sub-kickoff and re-dispatch if a
▎   conflict surfaces.

---

## Companion files referenced

- `design/phase_4d_trace_tighten_strategy.md` — strategy + 6
  locked decisions
- `design/phase_4d_trace_tighten_1_subkickoff.md` — Round 1
- `design/phase_4d_trace_tighten_2_3_subkickoff.md` — Round 2A
- `design/phase_4d_trace_tighten_4_subkickoff.md` — Round 2B
- `design/phase_4d_trace_tighten_5_subkickoff.md` — Round 3A
- `design/phase_4d_trace_tighten_6_subkickoff.md` — Round 3B
- `/tmp/pmars_solar_charger_v2.py` — solar_charger experiment
  baseline
- `renders/phase_4d_pmars/solar_charger_full_pipeline/` — pre-
  tightening baseline render
