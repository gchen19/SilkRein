# sch_gd writer-improvement — next-session kickoff (2026-06-13)

**For:** a fresh agent continuing the schematic-writer quality work on
`sch-gd-streamline-phase0`. Predecessor kickoff (the item list, full state):
`design/sch_gd_writer_improvement_kickoff_2026-06-12.md`. This doc is the
delta + what's next. Session memories: `project_sch_gd_items_2_4_7_20260613.md`,
`project_sch_gd_pierce_detector_refine_20260612.md`.

## Where things stand (all on `sch-gd-streamline-phase0`, PR SR-61 OPEN)

Branch `sch-gd-streamline-phase0` @ `0d08805`, PUSHED, PR SR-61 open against main.
Branch is BEHIND main (synced once at `dedea3c`; main has moved since — `git log
HEAD..origin/main`). The venv is the MAIN checkout's
(`~/SilkRoute/kicad_mcp/.venv`); worktree is `~/SilkRoute-p0`,
`PYTHONPATH=$PWD/kicad_mcp`. The gate train is `kicad_mcp/scripts/sch_gd_gate_train.sh`
(~55 min; `fast` mode skips slow registry+scaffold). **Do NOT edit product files
while scaffold runs** (seed-determinism spawns interpreters off the live tree).

### DONE this arc (committed)
- **⑧ gate train** + **① Slice 1 detector** — `8bd5fc3`. The "130 pierces" was
  ~70% false positives; `detect_glyph_pierce` refined to BODY-PENETRATION
  (`_glyph_pierce_run_pen` in `boundary_score.py`): real pierces **130→41**.
  Opt-in/diag-only. This is the prerequisite for ratcheting (③).
- **② QFN pin-name pile** — `02ee75e`. four_sided's inline QFN16 symbol resized
  (body+pins in LOCKSTEP, grid-aligned): `pin_text_over_pin_text` **44→16**,
  names readable, connectivity eyeball-verified. Fixture-DATA fix (the generic
  symbol path was already correct). 16 corner-overlap residuals remain.
- **④ four_sided faithfulness xfail RETIRED** — `0d08805`. `segments_match_file`
  now models serialize's grid-snap (drops sub-grid-snap-to-zero segments before
  counting), so the benign IO1 0.24mm jog no longer false-flags. Gate-only, ZERO
  emit/geometry/selection change. four_sided faithful 32/32.

### PARKED / DEAD-END (do NOT re-attempt as-is)
- **① Slice 2 ROTATION emitter fix** — parked on branch `sch-gd-glyph-rotation-wip`
  (pushed). It dropped the pierce metric but the USER REJECTED it: re-facing one
  glyph cascades through the shared occupancy, re-flows four_sided's layout, and
  collapses decap→pin stubs to floating glyph-only connections. **LESSON: eyeball
  CONNECTIVITY (do the decaps still wire to the pins?), not just the metric.**
  A real Slice 2 must reorient a glyph WITHOUT re-placing neighbours.

## What's next — priority order

The ONLY production-lex defect is ⑦ (i2c). Everything else (pierces, piles,
overlays) is diag-only — real to the eye, not yet in the scored objective.

### ⑦ i2c 2-LETHAL inter_net_wire_crossing — THE production LETHAL (research-grade)
Full diagnosis: `design/sch_gd_item7_i2c_crossing_findings_2026-06-13.md`.
The 2 LETHAL = SDA×+3V3, SDA×GND. **ROOT CAUSE PROVEN:** `glue.solve_layout`
(force-directed placer) scatters the pull-ups off their clean spec/gold seed, so
SDA (pin3, below the +3V3 rail) climbs past the +3V3/GND escapes to reach R1
(placed above the rail). **Monkeypatch `solve_layout`→identity (keep seeds) →
(0,0,5,8), ZERO LETHAL — a clean layout EXISTS.** No quick lever produces it:
`pin_anchor` REGRESSES (wire_over_pin_stub), pinning only pull-ups REGRESSES (U1
drifts), rail-spring down-weight REFUTED. **Fix = a topology-aware
lane-arbiter-family pass** that recognizes "N pull-ups → one IC's signal pins" and
lays them as a column aligned to the signal pins. Same class as the parked
lane-arbiter mosfet half (kickoff ⑤). Its own slice; full battery + render review.
On success delete `KNOWN_LETHAL_CARRIERS["i2c_bidir_ports"]` in
`tests/test_sch_gd_corpus_lethal_floor.py` (the ratchet → floor locks at (0,0)).

### ① Slice 2 (redo) — the 41 real pierces, LOCAL approach only
The dominant diag-only defect (wire-through-own-power-body). Producers:
`_rail_power_net`/`_place_power_keepout` (power_glyph_refine.py), `_place_flags`,
comb stubs. The rotation approach is REJECTED. A real fix must reorient/relocate
a glyph WITHOUT re-placing its neighbours or disturbing decap wiring — rotate in
place at the SAME sym_at, or a strictly single-glyph local pass that freezes
everything else, render-validated per fixture FOR CONNECTIVITY. Then ratchet (③).

### ③ Ratchet diag detectors into production — blocked on ①/②
`detect_glyph_pierce` / `detect_overlay_short` / `detect_pin_text_pile` /
`detect_annotation_stack` are diag-only. Promote one at a time, MEASURED, only
once the corpus is clean of that kind (else you turn 41 pierces / bq's 2 overlay
LETHALs into production failures). The slice-6 lock
(`test_registry_selects_recorded_combo`) makes accidental selection drift
impossible. `detect_overlay_short` (bq's 2) likely promotes first.

### ② residual — 16 QFN corner overlaps (smaller, optional)
four_sided's residual `pin_text_over_pin_text` are adjacent-side names meeting at
the 4 corners — a different geometry from the central pile. Lower priority.

## House rules learned this arc (READ)
- **Metric ≠ legibility. Eyeball CONNECTIVITY**, not just the defect count —
  the rotation passed the gate but broke four_sided's decap connections.
- For corpus-wide geometry changes: the SELECTOR scores the SERIALIZED artifact,
  so an in-memory-only change often does NOT shift selection — but a change that
  alters the EMITTED artifact (e.g. perturbing serialize-stage stub RELOCATES, as
  the ④ geometry-snap attempt did on 5 fixtures) DOES, and needs a registry sweep.
  Prefer the gate/measurement-level fix when the artifact is already correct.
- Parallelize INVESTIGATION (read-only agents, one findings doc each) while you
  implement hands-on; geometry IMPLEMENTATION serializes (shared goldens +
  battery + per-fixture eyeball).
- Golden regen: `golden.check_emit_golden(fx)` fast (recorded combo) /
  `check_selection_golden(fx)` slow (re-selects) under `SCH_GD_UPDATE_GOLDENS=1`.
- Renders: `python -m kicad_mcp.authoring.sch_gd.verification.corpus_render
  <YYYYMMDD-label>`. DIAG lex is a SUPERSET (all opt-in detectors) — compare
  same-flag runs only; production floor is lethal/HARD=0 except i2c.

## Loose ends
- PR SR-61 carries ①/⑧/②/④. Branch behind main — sync before merge (main syncs can
  shift sch_gd geometry; run golden_harness + faithfulness FIRST after a sync).
- Review renders: `renders/streamline/corpus-20260613-items-2-4-review/` (DIAG.md)
  + `renders/streamline/items-2-4-review-20260613/four_sided_qfn_before_after.png`.
