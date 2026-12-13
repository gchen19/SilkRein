# Next-session backlog — parallelizable work map (all agents)

*2026-06-21. Organized by COLLISION DOMAIN so N agents run without stepping on each
other. Rule: agents on the SAME branch share files → cap them; agents on DIFFERENT
branches/areas are free-parallel. Verify each branch's live state before starting
(memory is a snapshot).*

## Domain 1 — `greenfield-sch-motifs` (schematic gen) · cap ~3 agents
Shared files: `placer.py`, `motifs.py`, `auto.py`, `clutter_floor.py`, `serialize.py`.
See `io_labels/NEXT_SESSION_PARALLEL_PLAN.md` for the file partition.
- **E-A1** fan-down placer — `placer.py` + `auto.py` dispatch. (parallel ‖ E-A2)
- **E-A2** label-at-far-end — `motifs.py` label sites. (parallel ‖ E-A1)
- **Track 3a** `value_overlap` decap-column packing — `serialize.py` field placement
  (separate file → safe 3rd agent).
- **BARRIER** reconcile=ON + re-baseline both floors — serial, AFTER E-A1+E-A2.
- *Queued (4th agent only if partitioned to new functions in `auto.py`):*
  - NEW **FB voltage-divider motif** for `regulator_with_fb_and_indicator` (bigger build).
  - Broader **recogniser/motif coverage** (more part types).
  - `regulator`/`dual_ldo` decap-wiring placement half.

## Domain 2 — `pcb-pipeline-dev` (PCB placement) · free-parallel, separate lineage
Files: `authoring/pcb/*` — zero overlap with Domain 1.
- Make **`place_intent` the DEFAULT** (golden regen) — uniform placement_score lift
  already measured; this ships it.
- **proximity (0.91) / isolation (0.48) levers** — tune the intent objective.
- **P0 placement↔routing loop** — feed routability back into placement (the big one).

## Domain 3 — routing (`router-eval-*` / KRT submodule / freerouting) · free-parallel
Files: `references/KiCadRoutingTools`, freerouting backend — separate.
- **K1 net-class split** — fine-pitch nets → KRT, bulk → FR (fanout_then_krt banked).
- **K2 recipe-steer / K3 diagnose / K6 global-planner** (K6 = the only FR-replace path).

## Domain 4 — datasheet → recipe (`phase19-*` / `library/*.json`) · HIGHLY parallel
Each recipe is its own file → many agents, no contention.
- **P2 more no-gold parts** — agent-as-VLM reads a datasheet PDF → `library/<part>.json`
  + held-out tests (the c23 pattern). One part per agent.
- **c23 gold board** for true ε; **live-path API diff**.

## Domain 5 — core-authoring product bugs · free-parallel, isolated files
- **op-amp multi-gate V± bug** (CONFIRMED): `authoring/sch/emit.py:535` hardcodes
  `(unit 1)` → multi-gate symbols (LM358 etc.) drop their V+/V− pins. Self-contained fix.
- **power-symbol bbox not reserved by placer** — `motif_footprint` reserves part
  body+pins+text but NOT the appended PowerSym glyphs/labels (a placer gap, not a scorer
  bug). Touches `placer.py` → coordinate with Domain 1 if taken there.

## Domain 6 — housekeeping · any agent, anytime
- **MEMORY.md over its size limit** (was 48.6 KB vs 24.4 KB cap) — trim index entries to
  one line; move detail into topic files.
- **Prune merged worktrees** — `io-label-suppression` is merged into
  `greenfield-sch-motifs` (`27915d8`); its worktree `~/SilkRoute-io-labels`
  can be removed.

## Suggested fan-out (≈8 agents, no collisions)
| agent | domain | item |
|---|---|---|
| 1 | greenfield | E-A1 fan-down placer |
| 2 | greenfield | E-A2 label-far-end |
| 3 | greenfield | Track 3a value_overlap packing |
| 4 | pcb-pipeline-dev | place_intent default + proximity/isolation |
| 5 | routing | K1 net-class split |
| 6 | datasheet | P2 — one new no-gold part recipe |
| 7 | core bug | op-amp multi-gate V± fix |
| 8 | pcb-pipeline-dev | P0 placement↔routing loop (or housekeeping) |

The reconcile BARRIER is the one hard sync (after agents 1+2). Everything else converges
only at the usual gates: `clutter_floor` + `oracle_floor` + `test_solar_charger_regression`,
PNG eyeball, diag detectors. Re-fetch + check `git log origin/<branch>` before any push.
