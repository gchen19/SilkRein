# Next-session kickoff prompt — Phase 4c-keepout orchestration

Copy the block below verbatim into the first message of the next
Claude Code session. Keep the `▎` prefixes — they render as a
callout.

The session orchestrates **3 parallel subagents in separate worktrees**
to land Phase 4c-keepout sub-phases 1+2, 4, and 6 concurrently. After
all three return, the orchestrator merges them back to main in the
right order, re-running the solar_charger round-trip after each merge
as the integration check.

---

▎ Context: kicad_mcp at `~/SilkRoute/kicad_mcp`,
▎ current main HEAD is `dac3795` ("Phase 4c-keepout planning:
▎ dedicated strategy doc + known-issues rows"). 344 schematic-side
▎ tests green; full suite passes. Python venv at
▎ `kicad_mcp/.venv/`. The `[embeddings]` extra is installed but
▎ subsystem inference (4c-text-3) doesn't use it — pure networkx.
▎
▎ Task: **orchestrate parallel implementation** of three Phase
▎ 4c-keepout sub-phases by spawning subagents in isolated git
▎ worktrees, then merging the results back to main in dependency
▎ order. This session is structurally different from prior
▎ slices: you spawn + monitor + merge, you don't write the
▎ implementation code yourself.
▎
▎ Read in order:
▎ 1. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4c_text_3_shipped.md`
▎    — the slice that surfaced keepout as a missing layer
▎    (57-part subsystem rendered as a tight cramp).
▎ 2. `design/phase_4c_keepout_strategy.md` — full strategy. Pay
▎    particular attention to:
▎    - **Phasing** section — six sub-phases, what each one does
▎    - **Locked decisions** — 6 invariants every sub-phase
▎      must respect (clearance default, who wins over keepout,
▎      iterate-not-optimize, severity, etc.)
▎    - **Recommended ordering** — 1 → 2 → 6 → 3 → 4 → 5
▎ 3. `design/phase_4c_known_issues.md` — K22-K26 are the rows
▎    that close at the end of this orchestration. Status of K20
▎    (half-closed by 4c-text-3 subsystem inference; visual half
▎    remains for 4c-keepout-6) is the success metric for one of
▎    the sub-phases.
▎
▎ Then read each sub-kickoff brief (you'll hand each to the
▎ corresponding subagent verbatim):
▎ - `design/phase_4c_keepout_1_2_subkickoff.md` — Group A:
▎   sequential pair (4c-keepout-1 body-aware FR repulsion, then
▎   4c-keepout-2 intra-subsystem spread). Both touch
▎   `_place_parts` so they run in the same worktree, sequentially.
▎ - `design/phase_4c_keepout_4_subkickoff.md` — Group B: post-emit
▎   collision walk on free-text annotations. Smallest of the
▎   three; lowest conflict surface.
▎ - `design/phase_4c_keepout_6_subkickoff.md` — Group C: new
▎   `infer_roles_from_topology` module. Lives in its own new
▎   file; zero conflict with the others.
▎
▎ Skip 4c-keepout-3 (label-stub vs body) and 4c-keepout-5 (power
▎ symbol vs body) for this orchestration. They're cosmetic-cleanup
▎ tail; ship them sequentially in a follow-up session after the
▎ structural pieces (1, 2, 6) and the lowest-risk cosmetic (4)
▎ have landed and been integration-tested.
▎
▎ ## Orchestration plan
▎
▎ Spawn 3 subagents in parallel via `Agent(isolation: "worktree")`.
▎ Each subagent gets:
▎ - **subagent_type**: `general-purpose`
▎ - **isolation**: `"worktree"`
▎ - **prompt**: the contents of the corresponding sub-kickoff
▎   brief, copied verbatim
▎ - **run_in_background**: `false` (foreground for orchestrator
▎   visibility — you want to see results as they land)
▎
▎ Recommended dispatch:
▎ - Spawn Group A and Group C in the same Agent batch (parallel
▎   tool calls in one message). Both are larger and start
▎   immediately.
▎ - Once Group A returns (or while it runs, in another message),
▎   spawn Group B. Group B is small enough that overlapping it
▎   with whichever of A/C is still running is fine.
▎
▎ ## Merge order (after subagents return)
▎
▎ Per the strategy doc's Recommended ordering (1 → 2 → 6 → 4):
▎
▎ 1. **Merge Group A first** (4c-keepout-1 + 4c-keepout-2). Both
▎    edits live in `_place_parts`; landing them together gives
▎    the FR loop the body-aware metric AND the intra-subsystem
▎    spread post-pass.
▎ 2. **Merge Group C second** (4c-keepout-6 role inference).
▎    New file; no conflict surface with Group A. After merge,
▎    the role-inference path becomes available to wire into
▎    `infer_and_partition_subsystems_to_sheets` (small follow-up
▎    edit; can be done during integration).
▎ 3. **Merge Group B third** (4c-keepout-4 annotation collision).
▎    Touches the emission tail of `build_sch`; no conflict with
▎    A or C. Goes last because it's the least structural.
▎
▎ ## Per-merge integration check
▎
▎ After each merge:
▎
▎ 1. Run `pytest tests/ --ignore=tests/test_phase_10b_corpus.py
▎    --ignore=tests/test_phase_10b_scorer.py -q`. Must pass.
▎ 2. Re-run `scripts/roundtrip_solar_charger_inference.py`. ERC
▎    must stay clean (0 errors, 0 warnings). Capture the new
▎    rendered PNGs at `renders/phase_4c_keepout/<sub-phase>/`.
▎ 3. Eyeball the cramped 57-part subsystem render — it should
▎    get progressively more legible across the three merges.
▎ 4. If any check fails, do not proceed to the next merge.
▎    Fix or revert the offending change first.
▎
▎ ## When to commit
▎
▎ Commit after each successful merge + integration check. Three
▎ commits total:
▎ - `Phase 4c-keepout-1+2: body-aware FR repulsion + intra-subsystem spread`
▎ - `Phase 4c-keepout-6: keepout-aware role inference`
▎ - `Phase 4c-keepout-4: annotation vs body collision walk`
▎
▎ Push after the final commit.
▎
▎ ## What to do if a subagent reports failure
▎
▎ Each sub-kickoff has explicit exit criteria. If a subagent
▎ returns with tests failing or canaries unclear:
▎
▎ - **Don't immediately retry.** The kickoff brief was wrong if
▎   the subagent couldn't satisfy it; retrying without changes
▎   produces the same failure.
▎ - **Read the subagent's summary + the failed test output.**
▎   Common modes: pre-existing assumption in `_place_parts` that
▎   the kickoff didn't anticipate; a fixture choice that exposed
▎   an edge case; a Decision conflict the strategy doc didn't
▎   pre-resolve.
▎ - **For pre-existing-assumption failures**: amend the
▎   sub-kickoff with the new constraint, dispatch a fresh
▎   subagent. The original worktree is preserved (the Agent tool
▎   reports its path); you can inspect the partial work without
▎   re-running.
▎ - **For Decision conflicts**: add a row to the strategy doc's
▎   "Locked decisions" table resolving the conflict, then
▎   re-dispatch.
▎ - **Hard-blocked (architectural surprise)**: surface to the
▎   user. Don't try to redesign mid-orchestration.
▎
▎ ## What to do if merges conflict
▎
▎ Group A's edits in `_place_parts` could conflict with Group C
▎ if Group C's role-inference module ends up importing helpers
▎ from `_place_parts` (it shouldn't — the role inference uses
▎ `lib_id` + net membership only). If a conflict surfaces:
▎
▎ - **Resolve manually as the orchestrator.** Don't re-spawn the
▎   subagent — the conflict is a merge-mechanics issue, not an
▎   implementation issue.
▎ - **Re-run the integration check after resolving.** The
▎   conflict resolution may have introduced a behavior shift
▎   that invalidates the subagent's tests.
▎
▎ ## Final integration step
▎
▎ After all three merges land:
▎
▎ 1. Wire 4c-keepout-6's `infer_roles_from_topology` into
▎    `infer_and_partition_subsystems_to_sheets` (in
▎    `kicad_mcp/authoring/sch_writer.py`). Single-edit
▎    integration: enrich `partitioned.parts` with inferred roles
▎    after subsystem inference, before returning.
▎ 2. Re-run the solar_charger round-trip. The 57-part subsystem
▎    should now render with role-driven layout (ICs central,
▎    decouplers adjacent, connectors edge) instead of the
▎    current cramp.
▎ 3. Capture the final render at
▎    `renders/phase_4c_keepout/integration_final/`.
▎ 4. Update `design/phase_4c_known_issues.md`: mark K22, K23,
▎    K25, K20 (visual half) as closed; reference the closing
▎    commits.
▎ 5. Update `design/phase_4c_keepout_strategy.md` § Phasing:
▎    mark sub-phases 1, 2, 4, 6 as **shipped**; leave 3 and 5
▎    as **pending** (cosmetic-cleanup follow-up).
▎ 6. Save a memory record at
▎    `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4c_keepout_shipped.md`.
▎ 7. Commit the integration edit + doc updates.
▎ 8. Push.
▎
▎ ## Don't touch
▎
▎ - 4c-keepout-3 (label-stub vs body) — sequential follow-up.
▎ - 4c-keepout-5 (power symbol vs body) — sequential follow-up.
▎ - PCB-side keepout — out of scope (DRC's job, separate slice).
▎ - The role taxonomy in `pcb_writer.ROLE_ENUM` — Group C only
▎   *infers* values from this set; doesn't add new roles.
▎ - Refactoring `_place_parts` for clarity — Groups A only changes
▎   the FR loop body and adds a post-pass; preserve every other
▎   stage's behavior.
▎
▎ ## Heads-up
▎
▎ - **Worktree cleanup.** `Agent(isolation: "worktree")`
▎   auto-cleans worktrees that produced no changes; preserves
▎   the path + branch when changes exist. After successful
▎   merge, you can `git worktree remove` the path manually if
▎   you want — but the runtime won't auto-clean post-merge.
▎ - **Subagent context.** Each subagent starts with **zero
▎   knowledge** of this conversation. The sub-kickoff briefs are
▎   the entire context they get. Read each brief before
▎   dispatching to confirm it's truly self-contained.
▎ - **Solar_charger round-trip is the canonical integration
▎   test.** Don't substitute a different testbed mid-
▎   orchestration. The 57-part cramp is the observable problem
▎   this whole phase exists to fix.
▎ - **Preserve byte-identical re-emit on existing canaries.**
▎   `voltage_divider`, `rc_filter`, `parallel_3`, `two_stage_lpf`,
▎   `role_grammar_minimal` — all should produce byte-identical
▎   PNGs unless the keepout pass legitimately moved a part. Diffs
▎   reviewed manually; accept only when the move is obviously
▎   the right fix.
▎ - **The strategy doc is the source of truth on Decision
▎   conflicts.** If a subagent's sub-kickoff appears to
▎   contradict the strategy doc, the strategy doc wins. Edit
▎   the sub-kickoff, re-dispatch.

---

## Companion files referenced

- `design/phase_4c_keepout_strategy.md` (commit `dac3795`) —
  full strategy + locked decisions for Phase 4c-keepout. The
  six-sub-phase plan, the recommended ordering, the testing
  strategy.
- `design/phase_4c_keepout_1_2_subkickoff.md` — Group A brief
  (sequential pair). Hand to subagent verbatim.
- `design/phase_4c_keepout_4_subkickoff.md` — Group B brief
  (annotation collision). Hand to subagent verbatim.
- `design/phase_4c_keepout_6_subkickoff.md` — Group C brief
  (role inference). Hand to subagent verbatim.
- `design/phase_4c_known_issues.md` — K22, K23, K24, K25, K26,
  K20 status. Update as sub-phases close.
- `scripts/roundtrip_solar_charger_inference.py` — integration
  test harness. Re-run after each merge.
- `renders/phase_4c_text_3/round_trip_solar_charger/` — current
  cramped baseline render to compare against.
