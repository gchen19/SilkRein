# Default-suite triage kickoff — 38 reds → 0, so green means green again

**Status: kickoff (design only), written 2026-06-10** immediately after
PR SR-50 (phase 17 sessions 11-13) merged to main (`08d5667`). Dedicated
maintenance session, started from clean main — NOT a phase-17 continuation.

**Why this session.** The full default suite on main is
**3104 passed / 38 failed** (2:21 h run, 2026-06-10). Those 38 actively
undermine the ratchet discipline every session depends on: attributing a new
failure today required a clean worktree at the base commit just to prove it
pre-existed, and any genuine regression hiding among 38 standing reds is
invisible. Mission: every default-suite test is green, honestly — fixed,
re-ratcheted at measured truth, or guarded/xfailed *with a written reason* —
never silently weakened.

The user's standing policy applies (zero-wire-defects feedback, 2026-06-10):
floors ratchet at TRUE measured values; `xfail` → ratchet only when there is
no clean candidate; deleting or loosening an assert without a design note is
forbidden.

---

## 0. Mission (one line)

> Default `pytest` on main: 38 failed → **0 failed**, with every change
> classified (fix / honest re-ratchet / env-guard / quarantine-with-note),
> one cluster per commit, bisect-before-rebaseline.

## 1. W0 — branch hygiene warm-up (mechanical, do first)

Durability pass over stranded work (verified against git 2026-06-10):

| branch / worktree | state | action |
|---|---|---|
| `sch-gd-streamline-phase0` (worktree `SilkRoute-p0`) | **10 commits unpushed + UNCOMMITTED edits** in sch_gd (glue/wire_cleanup/registry/selection/spec_canon) — highest loss risk | commit (or stash-with-name) + push; do NOT merge |
| `phase-11-datasheet-to-schematic` | 3 ahead of origin | push |
| `phase17-session6-real-parts` | no upstream | push |
| `schematic-gd` | no upstream (old session-3 docs) | push or document as superseded |
| memory claims `sch-gd-taste-correctness` (~22 commits, 5 shipped items) | **branch does NOT exist locally** | reconcile: check origin/PRs; if merged or renamed, FIX THE MEMORY; if lost, say so loudly |

Push for durability only — no merges without review. Then update the stale
memory entries.

## 2. W1 — the failure inventory (already harvested)

38 failed in the full run; 47 in `.pytest_cache/v/cache/lastfailed` (the
extra 9 are stale cache from `-m ""` runs — verify and ignore). Three were
already reproduced at pre-session base `8dbe129` in a clean worktree
(`test_force_path_return_vias`, `test_tps61235_split`,
`test_oscillator_template`) — the worktree recipe is in §5.

Clusters, with suspected shape (NOT verified — that's the session's job):

### C1 — `test_authoring_hierarchical` ×10 (the oldest, documented since 2026-06-09)
`cross_sheet_net_*`, `determinism`, `*label_honors_direction*`,
`power_net_stays_as_power_symbols`, `root_sheet_box_sized_by_part_count`,
`single_sheet_net_stays_local_label`, `two_sheet_project_file_layout`,
`extractor_round_trips_hier_label_direction`.
Whole-file failure smells like ONE emitter change (label/direction handling
from the sch_gd era?) rather than 10 bugs. Bisect one representative test
first; the rest likely fall together.

### C2 — solar_charger schematic-quality floors ×13
`test_trace_tighten_{lib_symbol,root_rail,wire_crossing,chainless_label,
label_wire_aware×3}`, `test_trace_solver_{labels,degenerate,detour}`,
`test_directional_labels`, `test_solar_charger::test_dsn_export`,
`test_boundary_score`.
These assert solar_charger label/crossing/lib-symbol drop floors — directly
in the zero-wire-defects mandate's territory. A floor moved by an unknown
commit is a BUG until bisect proves it intentional; only then re-ratchet at
the measured value (tighter where possible, never silently looser).

### C3 — sch_gd geometry/determinism ×8
`test_pool_from_geometry` ×4 (obstacle multiset / score parity),
`test_connection_aware_orient` ×3 (byte-identity + lethal no-regress),
`test_sch_gd_scaffold::test_pipeline_is_deterministic_across_hash_seeds`.
Byte-identity failures usually mean a default changed somewhere upstream —
find the commit, decide intentional-vs-accident, re-baseline only with the
commit cited.

### C4 — environment-dependent ×6
`test_extraction_glue` ×4 (structured-error paths for unsupported families),
`test_threed_generate` (FreeCAD oracle), `test_threed_resolve`,
`test_openems_mesh`.
First check tool availability (FreeCAD / openEMS / extractor fixtures); if
the failure is "tool missing", the fix is a clean `_require_*` skip guard
(the `_require_ipc` convention), not an xfail. If tools ARE present, treat
as real.

### C5 — strategic-copper / recipe graders ×5
`test_force_path_return_vias::test_return_vias_replace_board_wide_grid`
(measured today: `assert 13 > 4 + 10` — a via-count drift, plausibly from
the E4 multi-via returns era), `test_tps61235_split` (split-beats-solid on
the real part), `test_coupling_split_acceptance` ×3 (same family).
These three files share the split/return-via graders — likely one or two
root causes. Pre-verified at `8dbe129`: NOT from session 13.

### C6 — singletons ×3
`test_board_spec::test_list_fab_profiles_has_three` (profile list probably
grew — trivially stale), `test_audit_placement_optimization[branching_signal]`
(documented flaky since session 9 — deflake or quarantine with a strict
note), `test_within_cluster_wire_length[F2_star_two_clusters]`,
`test_oscillator_template::test_rotated_osc_drawn_not_labeled`.

## 3. The triage protocol (every cluster, in order)

1. **Reproduce on main** (fresh, no cache).
2. **Reproduce at an older base** in a clean worktree (recipe in §5) to
   date the breakage; `git bisect run pytest <one representative>` when the
   range is wide. The bisect commit goes in the fix's commit message.
3. **Classify**: genuine bug → fix; intentional change w/ stale test →
   update test citing the commit; drifted floor → re-ratchet at measured
   truth; env-missing → skip guard; flaky → 3 consecutive runs to confirm,
   then deflake or `xfail(strict=False)` + tracking note.
4. **One cluster per commit**, message stating the classification.
5. Re-run the cluster's file(s) + any sibling files sharing the touched code.

## 4. What NOT to do

- No floor loosening without the bisected cause in the commit message.
- No deleting asserts; no blanket `xfail` sweeps.
- Don't touch the freerouting-marked capstones — all 41 green on main
  (2026-06-10), out of scope.
- Don't "fix" C4 by installing tools into asserts — guard and skip.
- Don't start phase-17 work (PMID dogleg etc.) in this session.

## 5. Key files / recipes

| what | where |
|---|---|
| failure list (47 cached / 38 real) | `kicad_mcp/.pytest_cache/v/cache/lastfailed` + this doc §2 |
| clean-worktree repro recipe | `git worktree add /tmp/base <sha>`; run `cd /tmp/base/kicad_mcp && <main>.venv/bin/python -m pytest <test> -p no:cacheprovider` — imports resolve to the WORKTREE (verified via `kicad_mcp.__file__`); remove with `git worktree remove --force` |
| zero-defects policy | memory `feedback_zero_wire_defects_and_render_diagnostics` |
| known-flaky precedent | `test_audit_placement_optimization[branching_signal]` (session 9 memory) |
| pre-existing-since notes | session 10/12 memories ("10 hierarchical PRE-EXISTING", "2 solar label tests fail on clean HEAD") |

## 6. Environment / budget

Full default suite ≈ **2:21 h** — run it exactly twice (once mid-session
after C1-C3 land, once as the final gate); per-cluster files run in seconds
to ~2 min. No Freerouting/Java needed. Budget: C1 + C2 are the unknowns
(bisects may be slow on 2.3 h-suite-era history — bisect with the single
representative test only); C4/C6 are likely quick. If a cluster resists
classification after ~3 bisect rounds, quarantine it honestly
(`xfail(strict=False)` + note + memory entry) and move on — the mission is
a trustworthy green gate, not 38 root-cause monographs in one session.
