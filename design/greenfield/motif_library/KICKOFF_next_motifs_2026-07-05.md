# Motif-library — next-wave KICKOFF (parallelizable) — 2026-07-05

**Base tip:** `greenfield-sch-motif-library @ 9e4de869` (pushed to origin).
This is the post-Tier-B state: 27 primitives registered, all 4 Tier-B levers
(current_mirror, back_to_back_fet, comparator_open_drain, instrumentation_amp)
COMPLETE. Gate-train BLESSED (logs `.../gate_train/20260705-142917`).

## What remains (catalogued but UNIMPLEMENTED)

Cross-referenced the 4 research catalogs in `design/greenfield/motif_library/research/`
against the 27 registered primitives. Each row below is an **independent** work
item — one recognizer + emitter + fixture + golden — so they fan out cleanly,
**one agent per motif, one worktree each**.

| # | Motif | Catalog (rank) | Value | Notes / dependency |
|---|-------|----------------|-------|--------------------|
| 1 | **Transimpedance amp (TIA)** | opamp_circuits Rank 6 | HIGH | Photodiode front-end. Introduces the **Rf‖Cf parallel-pair** emit geometry (new). BUILD FIRST — unlocks #2. |
| 2 | **Differentiator** | opamp_circuits Rank 7 | LOW-MED | Integrator's sibling (integrator done). Reuses TIA's Rf‖Cf pair → cheap once #1 lands. |
| 3 | **LC output filter** | rc_rlc Rank 5 | MED | Post-regulator ripple (gated motif). |
| 4 | **T filter (L-C-L / R-C-R)** | rc_rlc Rank 7 | MED | EMI / attenuator. |
| 5 | **Pi filter (C-L-C)** | rc_rlc Rank 6 | LOW | ⚠ VERIFY vs existing `ferrite_bead_pi` FIRST — may already be covered; if so, close as done. |

DEFERRED (catalog says lowest value): series voltage reference + bypass
(comparator_reference_bias Rank 7).

**Recommended parallel wave:** agents for #1, #3, #4 concurrently (fully
independent); do #2 AFTER #1 merges (shares geometry); #5 is a 15-min
verification task, not a build, unless the check shows a real gap.

## Per-motif recipe (proven on instrumentation_amp)

Work in a fresh worktree branched **explicitly off `greenfield-sch-motif-library`**
(NOT session-start HEAD — see the stale-base gotcha below). Env: run from
`kicad_mcp/`, venv = `~/SilkRoute-motiflib/kicad_mcp/.venv/bin/python`.

1. **Fixture** — `kicad_mcp/tests/datasets/hand_authored_references/<motif>/spec.json`.
   Placeholder symbols are fine; the recognizer keys on topology/roles, not part
   names. Fixture must be ERC-clean-able.
2. **Recognizer + emitter** — new `kicad_mcp/kicad_mcp/authoring/sch_gd/layer2_templates/<motif>.py`.
   Follow `instrumentation_amp.py` (full Primitive) or a Tier-B lever if it only
   re-arranges an existing primitive's output. `register()` at module end.
3. **Register** — add the import line to `layer2_templates/__init__.py` (order
   matters: later primitives can claim/skip earlier matches — see how
   `opamp_difference.detect` skips the in-amp diff gate).
4. **Dev-gate loop** — `.venv/bin/python scripts/motif_dev_gate.py <motif> [--combo k=v] --label <name>`.
   Renders to `renders/schematic/<date>/<label>/` + scores the **serialized**
   artifact. Iterate until **lex = (0,0,*,*)** (0 lethal, 0 hard).
5. **Gate the artifact** — MANDATORY: 0 lethal/hard in the SERIALIZED lex (not
   in-mem `res.lex`), `kicad-cli sch erc` = 0 errors (isolated_pin_label on
   external interface pins + missing_unit on unused gates are EXPECTED/benign),
   and netlist_ok. This trio is the completeness gate.
6. **Record golden** — `SCH_GD_UPDATE_GOLDENS=1 .venv/bin/pytest tests/test_golden_harness.py -k <motif>`
   → creates `tests/goldens/sch_gd_emit/<motif>.canon.sch` + `.combo.json`.
   Verify `test_emit_golden_fast[<motif>]`, `test_corpus_lethal_hard_floor[<motif>]`,
   `test_netlist_equiv_inprocess[<motif>]` all PASS.
7. **Recognizer test** — `tests/test_<motif>_recognizer.py` (see current_mirror's).
8. **Commit** — `git add` the EXACT files only (fixture spec + <motif>.py +
   __init__.py + the 2 golden files + the test). Verify `git status` staged-set
   before commit. Message ends:
   `Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>`.

## Merge + bless (integrator, NOT the per-motif agents)

Each agent leaves a committed branch `motif/<name>` off `9e4de869`. The
integrator then, per motif or as a batch:
- FF/merge into `greenfield-sch-motif-library` (registration lines + goldens are
  append-only → union-merge; conflicts only in `__init__.py` / `MOTIF_SPRINT_LOG.md`).
- **Gate-train bless** in a CLEAN detached worktree (the pattern that worked
  today): `git worktree add --detach <path> <tip>`; then from its `kicad_mcp/`:
  `PYTEST=~/SilkRoute-motiflib/kicad_mcp/.venv/bin/pytest bash scripts/sch_gd_gate_train.sh full`.
  Interpret against the documented baseline: **scaffold ✅222, port_labels ✅16,
  scorecard 44F, registry 23F, lever_invariants 19F** — ALL 86 fails are
  unprovisioned-vendor-lib parts + `indicator_not_anchored`×2 + `diff_pair_mirror`.
  Bless = the new motif adds ZERO new failures AND its own floor/golden/netlist
  tests pass (verify by name; pytest hides passing names).

## GOTCHAS (each bit us at least once)

- ⚠ **Stale-base**: agent-worktree isolation branches from SESSION-START HEAD,
  not live HEAD. Branch each agent EXPLICITLY off `greenfield-sch-motif-library`
  (now `9e4de869`, pushed) so they get the in-amp + Tier-B work.
- ⚠ **Concurrent gerber session**: `~/SilkRoute-motiflib` working tree
  has UNCOMMITTED gerber_inspect changes from ANOTHER session (render_dir.py,
  server.py, pyproject.toml, gerber_inspect.py, test_gerber_inspect.py, scratch/,
  tps22917.pdf). DO NOT commit or stash those. Explicit `git add` only.
- ⚠ **Score the SERIALIZED lex**, not `res.lex`. In-mem `build_pool_from_geometry`
  pierce reads DIVERGE from serialized for lib-overridden glyphs (PWR_FLAG V±):
  the in-mem gate mis-optimizes them. Gate geometry-moves on the FULL diagnose
  lex, not a narrow kind-subset (the SR-79 gate-blindness lesson).
- ⚠ **PWR_FLAG glyph body is NOT modeled** by `_RAIL_EXTENT`/`_GND_EXTENT` → the
  glyph-pierce refiner mis-optimizes V± flags. For external interface inputs:
  place a naming LABEL + a zero-stub PWR_FLAG AT the pin (no hand stub — let the
  placer stub it); a hand stub or relocated flag drags the wire through its own
  glyph body.
- ⚠ **Gate-train**: `/tmp` flock queues trains box-wide (don't work around it);
  box is SHARED (8 other repos' runners) + bursty — a parallel `pytest -n8` can
  SIGTERM-kill the slow groups (scaffold/lever_invariants). Run the bless on a
  quiet box. DON'T edit product files while it runs (scaffold spawns fresh
  interpreters off the live tree). DON'T wrap in `timeout`. The script's fallback
  pytest path points at the WRONG repo — pass `PYTEST=…motiflib…/.venv/bin/pytest`.
- ⚠ **Verify `git status` staged-set before every commit** — a bad batched
  `git add` pathspec once dropped a golden+baseline.

## Open library-polish issues (NOT new motifs)
- **SR-126** — 4 residual glyph-pierces on existing fixtures; needs a
  serialized-gated WIRE reroute (move the piercing wire's final approach). Deferred.
- **SR-128** — cosmetic: opamp_difference Cvn/Rf label overlap (decap-orientation).
