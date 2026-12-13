# Next-session kickoff prompt — Phase 4d-trace-solver orchestration

Copy the block below verbatim into the first message of the next
Claude Code session. Keep the `▎` prefixes — they render as a
callout.

The session orchestrates **4 subagents (one sequential pair + one
sequential triplet, scheduled across 3 rounds)** to land Phase
4d-trace-solver sub-phases 1+2, 3, 4, 5 in dependency order.

---

▎ Context: kicad_mcp at `~/SilkRoute/kicad_mcp`,
▎ `phase_4d_trace_solver_strategy.md` shipped, no implementation
▎ yet. Current main HEAD is the integration-final commit
▎ `a77e6f6` (Phase 4c-keepout integration). 397 schematic-side
▎ tests green; full suite passes. Python venv at
▎ `kicad_mcp/.venv/`. The `[embeddings]` extra is installed but
▎ trace-solver work doesn't use it.
▎
▎ Task: **orchestrate sequential implementation** of four Phase
▎ 4d-trace sub-phases by spawning subagents in isolated git
▎ worktrees, then merging results back to main in dependency
▎ order. Spawn + monitor + merge — do NOT write implementation
▎ code yourself.
▎
▎ ## Permission allow-list precondition
▎
▎ Before spawning any subagent, **verify** that
▎ `.claude/settings.local.json` contains:
▎ ```
▎ "Edit(~/SilkRoute/.claude/worktrees/**)"
▎ "Write(~/SilkRoute/.claude/worktrees/**)"
▎ "Bash(touch:*)"
▎ "Bash(mkdir:*)"
▎ ```
▎ These were added during 4c-keepout orchestration (see
▎ `project_phase_4c_keepout_shipped.md` memory record). Without
▎ them, subagents in `Agent(isolation: "worktree")` mode hit
▎ persistent Edit/Write denials and stop without writing any
▎ code. **DO NOT spawn until verified.**
▎
▎ Read in order:
▎ 1. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4c_keepout_shipped.md`
▎    — the prior orchestration session's outcome + the
▎    permission gotcha.
▎ 2. `design/phase_4d_trace_solver_strategy.md` — full strategy.
▎    Pay particular attention to:
▎    - **Phasing** section — five sub-phases, what each one does
▎    - **Locked decisions** — 7 invariants every sub-phase
▎      must respect
▎    - **Recommended ordering** — 1 → 2 → 3 → 4 → 5
▎ 3. `design/phase_4d_pmars_strategy.md` — sibling strategy doc.
▎    Trace-solver ships first; PMARS comes after. Skim only;
▎    don't dispatch any pmars work this session.
▎
▎ Then read each sub-kickoff brief (you'll hand each to the
▎ corresponding subagent verbatim):
▎ - `design/phase_4d_trace_1_2_subkickoff.md` — Round 1: MST
▎   connection-pair grouping + drawn trace-line emission. Both
▎   touch new module `kicad_mcp/authoring/trace_solver/` so they
▎   ship together in one worktree, sequentially.
▎ - `design/phase_4d_trace_3_subkickoff.md` — Round 2A: parallel-
▎   trace overlap shift. Small, post-pass on Round 1 output.
▎ - `design/phase_4d_trace_4_subkickoff.md` — Round 2B: smart
▎   net-label placement. Medium, changes label policy in
▎   `build_sch`.
▎ - `design/phase_4d_trace_5_subkickoff.md` — Round 3: trace
▎   cleanup. Small, runs after R2A + R2B.
▎
▎ ## Orchestration plan
▎
▎ ### Round 1: foundation
▎ Spawn one subagent for `phase_4d_trace_1_2_subkickoff.md`.
▎ Wait. Merge. Run integration check. Pin Round 1 reference
▎ render.
▎
▎ ### Round 2: parallel post-passes
▎ Spawn TWO subagents in parallel (one Agent batch, two
▎ tool calls in one message):
▎ - 4d-trace-3 (parallel-shift) — operates on emitted segments
▎ - 4d-trace-4 (smart labels) — changes label-vs-draw policy
▎ Both run on Round 1's output. Different concern surfaces;
▎ should not conflict.
▎ Wait both. Merge in order: 4d-trace-3 first (smaller diff,
▎ post-pass), then 4d-trace-4. Integration check after each.
▎
▎ ### Round 3: cleanup
▎ Spawn one subagent for `phase_4d_trace_5_subkickoff.md`.
▎ Runs after R2 lands. Merge. Final integration check.
▎
▎ Each subagent gets:
▎ - **subagent_type**: `general-purpose`
▎ - **isolation**: `"worktree"`
▎ - **prompt**: contents of the corresponding sub-kickoff brief,
▎   copied verbatim
▎ - **run_in_background**: `true` (you don't need to wait inline)
▎
▎ ## Per-merge integration check
▎
▎ After each merge:
▎
▎ 1. Run `pytest tests/ --ignore=tests/test_phase_10b_corpus.py
▎    --ignore=tests/test_phase_10b_scorer.py -q`. Must pass.
▎ 2. Re-run `scripts/roundtrip_solar_charger_inference.py`. ERC
▎    must stay clean (0 errors, 0 warnings). Capture the new
▎    rendered PNGs at `renders/phase_4d_trace_solver/<sub-phase>/`.
▎ 3. Per-round metrics to log (in your terminal status update,
▎    not a committed file):
▎    - Round 1 close: total wire length emitted, total bend count
▎    - Round 2A close: parallel-overlap residual count
▎    - Round 2B close: total label count, ERC label_dangling count
▎    - Round 3 close: segment count, duplicate-segment count
▎ 4. If any check fails, do not proceed to the next merge.
▎    Fix or revert the offending change first.
▎
▎ ## When to commit
▎
▎ Commit after each successful merge + integration check. Four
▎ commits total:
▎ - `Phase 4d-trace-1+2: MST connection grouping + drawn trace lines`
▎ - `Phase 4d-trace-3: parallel-trace overlap shift`
▎ - `Phase 4d-trace-4: smart net-label placement`
▎ - `Phase 4d-trace-5: trace cleanup`
▎
▎ Push after the final commit.
▎
▎ ## What to do if a subagent reports failure
▎
▎ Same protocol as 4c-keepout orchestration:
▎ - Don't immediately retry — the brief was wrong if the agent
▎   couldn't satisfy it
▎ - Read the agent's summary + the failed test output
▎ - For pre-existing-assumption failures: amend the sub-kickoff
▎   with the new constraint, dispatch a fresh subagent
▎ - For Decision conflicts: add a row to the strategy doc's
▎   "Locked decisions" table, then re-dispatch
▎ - Hard-blocked: surface to the user
▎
▎ Note: the SendMessage tool is not available in this harness;
▎ resuming a completed agent isn't possible. Only fresh dispatch.
▎
▎ ## Final integration step
▎
▎ After all four merges land:
▎
▎ 1. Re-run the solar_charger round-trip. ERC must stay clean.
▎    The 57-part `subsystem_1` should now render with drawn
▎    wire chains instead of label repetitions.
▎ 2. Capture the final render at
▎    `renders/phase_4d_trace_solver/integration_final/`.
▎ 3. Update `design/phase_4c_known_issues.md`: mark K24 + K26
▎    as closed; reference the closing commits. (Both subsumed
▎    by the trace solver per strategy doc § Relationship to
▎    other phases.)
▎ 4. Update `design/phase_4d_trace_solver_strategy.md` § Phasing:
▎    mark sub-phases 1, 2, 3, 4, 5 as **shipped**.
▎ 5. Save a memory record at
▎    `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_solver_shipped.md`
▎    summarizing what landed + key thresholds tuned.
▎ 6. Add a `THIRD_PARTY_NOTICES.md` at repo root if 4d-trace-1+2
▎    ported any code from `tscircuit/schematic-trace-solver`.
▎ 7. Commit the integration edit + doc updates.
▎ 8. Push.
▎
▎ ## Don't touch
▎
▎ - PMARS sub-phases (4d-pmars-1..6) — separate strategy,
▎   separate orchestration in a future session.
▎ - The placer (`_place_parts`) — trace-solver runs after
▎   placement, doesn't change positions.
▎ - The keepout passes (4c-keepout-1+2+4+6) — composes cleanly
▎   with trace-solver; preserve.
▎ - Existing `(label …)` emission for power symbols — power
▎   symbols stay; only the per-pin signal labels change.
▎ - Round-trip extraction (`extract_spec`) — preserve byte-
▎   identical re-emit when the source already has wires.
▎
▎ ## Heads-up
▎
▎ - **License attribution.** If 4d-trace-1+2 ports code from
▎   `tscircuit/schematic-trace-solver` (MIT), each ported helper
▎   needs a comment-attribution line + a `THIRD_PARTY_NOTICES.md`
▎   entry. See strategy doc § Source-attribution.
▎ - **Subagent context isolation.** Each subagent starts with
▎   zero knowledge of this conversation. Sub-kickoff briefs are
▎   self-contained.
▎ - **Solar_charger round-trip is the canonical integration
▎   test.** Don't substitute a different testbed mid-orchestration.
▎ - **Preserve byte-identical re-emit on round-trip** — if the
▎   source `.kicad_sch` already has wires from extraction, the
▎   trace solver should bypass and preserve them. Recommended
▎   gate: `build_sch(use_trace_solver=True)` opt-in flag, default
▎   `False` initially so existing canaries stay unaffected; flip
▎   to `True` only on fresh emit (i.e., when no wires came from
▎   the source spec).
▎ - **The strategy doc is the source of truth on Decision
▎   conflicts.** If a sub-kickoff appears to contradict it, the
▎   strategy doc wins — edit the sub-kickoff, re-dispatch.

---

## Companion files referenced

- `design/phase_4d_trace_solver_strategy.md` — full strategy + 7
  locked decisions
- `design/phase_4d_pmars_strategy.md` — sibling strategy (skim)
- `design/phase_4d_trace_1_2_subkickoff.md` — Round 1 brief
- `design/phase_4d_trace_3_subkickoff.md` — Round 2A brief
- `design/phase_4d_trace_4_subkickoff.md` — Round 2B brief
- `design/phase_4d_trace_5_subkickoff.md` — Round 3 brief
- `design/phase_4c_known_issues.md` — K24 + K26 close in this
  orchestration
- `scripts/roundtrip_solar_charger_inference.py` — integration
  test harness
- `renders/phase_4c_keepout/integration_final/` — current
  baseline render
