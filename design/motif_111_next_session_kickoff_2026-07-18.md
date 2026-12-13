# Motif HARD-carrier lane — next-session kickoff (2026-07-18)

Scope: the SR-111/SR-104 motif-quality lane on `greenfield-sch-motif-library`,
continuing from the #111b coupled_mirror arc (PRs SR-281/SR-289/SR-290 all MERGED;
fix live on BOTH lineages).

## State at tip `7ff198ef` (measured 2026-07-18, dev gate --auto)

| fixture            | lex (L,H,S,C) | combo             | note |
|--------------------|---------------|-------------------|------|
| diff_pair_mirror   | (0,0,1,7)     | {coupled_mirror}  | #111b fix HOLDING |
| crystal_load_caps  | (0,1,0,1)     | {} (no levers)    | was (0,2,0,2) in the issue; 1 HARD left |
| opamp_sallen_key   | (0,0,1,6)     | —                 | score-clean; problem is ARCHITECTURE not lex |

Baseline renders: `kicad_mcp/renders/schematic/2026-07-18/<fixture>-kickoff-baseline/`.

## Lane 1 — SR-111(c) crystal_load_caps, the last measured HARD

The one remaining HARD is `wire_through_own_power_body`: a wire runs 3.04 mm
through the GND glyph body at (152.4, 121.67) (`overlap_area_mm2: 0.304`, see
`crystal_load_caps.diag.json` in the baseline render dir). Auto-pick selects
NO levers, so this is the bare emitter's power-glyph placement, not a lever
interaction.

Attack order:
1. Check the salvaged `power-glyph-avoid-pierce` lever patch in
   `kicad_mcp/scratchpad/lever_patches_2026-07-16/` (worktree-cleanup salvage)
   before writing anything new.
2. Compare main's SR-280 destack lever (PR SR-299) — same defect family; a port
   may be cheaper than a fresh fix. Note greenfield's power_glyph_refine is
   pre-SR-183 (SR-177), so any pgr-based approach must NOT rely on last-actor
   ordering.
3. Gotcha from #111b: `detect_glyph_pierce` masks foreign
   `wire_over_power_glyph` (memory 280_power_glyph_destack) — verify with
   diagnose, not the detector alone.

Acceptance: crystal_load_caps auto-pick (0,0,*,*); corpus byte-identity for
all other golden-backed fixtures; goldens re-recorded; render eyeballed;
ERC 0 + netlist equiv; fast train GREEN (DESELECT wiring now applied on this
lineage — SR-289).

## Lane 2 — SR-111(a) opamp_sallen_key / rc_lowpass coupling

Still on the registration-order workaround: sallen_key registers AFTER
rc_lowpass so its `position_overrides` win on merge, and rc_lowpass's stale
+IN wire stubs are tolerated as same-net (documented in
`opamp_sallen_key.py`'s docstring). Build the upstream **rc_lowpass
op-amp-bootstrap guard** from the issue brief so Sallen-Key owns its own +IN
network.

Acceptance: no registration-order dependence (prove by swapping registration
order in a test), sallen_key + rc_lowpass fixtures byte-identical or a
render-reviewed diff, decoy suite still green.

## Lane 3 — SR-126 scorer gap (adjacent, high leverage)

Production `lex_vector` misses a `wire_through_own_power_body` HARD that
`corpus_render.diagnose` catches — the EXACT class from #111b and Lane 1, so
the selector can be blind to the defect while sweeping combos. Close with a
parity gate: for every corpus fixture, lex_vector's HARD set ⊇ diagnose's
wire_through_own_power_body findings (or unify on one primitive).

## Lane 4 — SR-194 vendor golden unification (background)

The 21 vendor fixtures (adp5052 … tps7h4012) still have no committed
goldens; they generate 42 dynamic deselects on both lineages. Recording
reviewed baselines shrinks the known-red surface and un-deselects
lane_arbiter/netlist statics incrementally.

## Practical state / gotchas

- Worktree: `~/SilkRoute-diffmirror` on `greenfield-sch-motif-library`.
  Its venv console-script shebangs were repaired 2026-07-16 (they pointed at
  the deleted SilkRoute-motiflib worktree) — if `.venv/bin/pytest` breaks
  again after a cleanup, `sed` the shebangs or use `.venv/bin/python -m pytest`.
- Train: `PYTEST=$PWD/.venv/bin/pytest scripts/sch_gd_gate_train.sh fast`
  (tier POSITIONAL, from `kicad_mcp/`); ci_deselect wiring is live since SR-289
  so GREEN means green. Box flock queues trains; expect 3h+ groups when
  another session's train interleaves.
- CI: smoke applies ci_deselect and is GREEN on this lineage since the
  `5417757e`/`e76a7eac` cherry-picks + `f1c2ede0` (pgr dual_ldo, SR-177 class).
  The `test` workflow stays RED on lineage PCB drift under KiCad 10.0.4 —
  advisory, documented, do not chase it from this lane.
- Dev gate: `.venv/bin/python scripts/motif_dev_gate.py <fixture> --auto
  --label <label>` → annotated render + diag.json under
  `renders/schematic/<date>/<label>/`.
