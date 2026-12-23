# `design/` — design + planning docs

Two kinds of files live here:

- **REFERENCE** (strategy / phasing / known-issues / format specs) — long-lived
  docs you'll come back to when reasoning about Phase 4 schematic authoring,
  PMARS placement, trace-solver tightening, or other major surfaces.
- **ACTIVE** kickoffs / scope docs — currently driving work or queued for the
  next session.

51 SUPERSEDED kickoffs / sub-kickoffs / investigation reports moved to
`design/_archive/` on 2026-05-16. They cover work that has shipped (per the
project memory at `~/.claude/projects/-Users-user-SilkRoute/memory/MEMORY.md`)
and aren't load-bearing for future reasoning.

## Current top-level docs

### Reference (long-lived)

| file | one-line summary |
|------|------------------|
| `perf_baseline.md` | Performance budget formula + baseline timings for solar_charger build_project. |
| `phase_13_enhanced_erc.md` | Annotated-graph model for enhanced ERC categorization. Phase 13 design. |
| `phase_4c_intent_scope.md` | Schematic intent expression framework. Foundational scope for 4c rules R0–R27. |
| `phase_4c_keepout_strategy.md` | Long-running keepout work + status of record (which K-rules shipped). |
| `phase_4c_known_issues.md` | Running table of open 4c issues. Update as new ones arise. |
| `phase_4c_phasing.md` | Testbed-driven rule rollout framework. |
| `phase_4c_text_strategy.md` | Text-driven closed-loop strategy for intent expression (R21–R25). |
| `phase_4d_pmars_strategy.md` | PMARS hybrid corpus-based placement strategy. |
| `phase_4d_trace_solver_strategy.md` | Drawn-trace + smart-label routing strategy. |
| `phase_4d_trace_tighten_strategy.md` | Trace-solver tightening strategy (tighten 1-14). |
| `router_gap_review_2026-12-22.md` | What each router cannot do, which dials matter, package / layer / via policy, GPU, PDN and EM inputs, and the MCP surface. Rows in the folder of the same name. |
| `emissions_estimate_469.md` | Which EMI estimates a board file supports, with expected error, limit lines, and what is not attempted. Script and output in the folder of the same name. |
| `tscircuit_assessment.md` | Partnership / incorporation opportunities with tscircuit. |
| `architecture_schematic_pipeline.md` | End-to-end walkthrough of the Phase 4 schematic emission pipeline. **Start here** if you're new to the codebase. |

### Active (current / queued work)

| file | what it drives |
|------|----------------|
| `phase_10b_glue_kickoff.md` + `phase_10b_glue_scope.md` | Phase 10b glue: FootprintExtraction → .kicad_mod emitter. Not yet shipped. |
| `phase_4c_keepout_tighten_scope.md` | Micro-fixture-driven keepout closure. In progress. |
| `phase_4d_resolver_dedup_kickoff.md` | Resolver-dedup + bbox edges. Queued. |
| `phase_4e_next_session_kickoff.md` | Phase 4e (within-cluster optimizer + label cleanup) next-session brief. |
| `phase_4e_trace_optimizer_kickoff.md` | Phase 4e original kickoff. |

## What to do with archived docs

`design/_archive/` is read-only history. If you find yourself needing one of
those docs to understand a current decision, that's a signal the REFERENCE
docs are missing context — promote the relevant section here rather than
re-reading the kickoff. Don't add new files to `_archive/`.

## Where the work lives

- **Code**: `kicad_mcp/kicad_mcp/authoring/` (schematic emission), `…/trace_solver/`,
  `…/sch/` (subpackage for emit primitives + collision resolver).
- **Tests**: `kicad_mcp/tests/`. Contract suite lives in `test_obstacle_pool.py +
  test_trace_tighten_annotation_dedup.py + test_keepout_annotation.py +
  test_authoring.py + test_roundtrip_fidelity.py + test_keepout.py`.
- **Render bench**: `scripts/two_phase_render.py` — runs phase_b on solar_charger
  with the full pipeline and emits PNGs to `renders/phase_4d_two_phase/`.
- **Phase status**: `PHASES.md` is the top-level roadmap and per-phase shipped
  notes. `LIMITATIONS.md` enumerates known KiCad quirks and gotchas.
