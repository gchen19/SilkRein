# sch_gd floor sweep — next-session handoff (2026-07-02)

Branch `greenfield-sch-motifs`. Corpus legibility floor = **75** (baseline
`tests/goldens/sch_gd_emit/legibility_floor_baseline.json`). Issue SR-102.

## Immediate first action: gate train → push `aa0052c9`

**4 commits are UNPUSHED** (`origin/greenfield-sch-motifs` is at `15a19164`):
- `aa0052c9` — the ONLY functional change (L4 caption/title Reference foreign-body escape).
- `5584be88`, `d7e3634f`, `33934691` — docs (two negative-result analyses + L5 Phase-A).

`aa0052c9` is already validated (17/17 committed goldens byte-identical at PYTHONHASHSEED=0,
floor re-ratcheted for max38641, confinement-proven no other fixture changes, netlist-invariant
since only annotation TEXT moves). The **full gate train has NOT run** — the box was contended
the entire 2026-07-01 session (a competing corpus suite forking kicad-cli in waves).

- A background job `scratchpad/gate_when_quiet.sh` (launched 2026-07-01, pid may be stale) waits
  for loadavg < 8 + no kicad-cli forks, then runs `scripts/sch_gd_gate_train.sh` and writes
  `scratchpad/gate_train.out` + `kicad_mcp/logs/gate_train/<stamp>/`. **Check that log first.**
  If it never got a quiet window, run `scripts/sch_gd_gate_train.sh` (from `kicad_mcp/`) when the
  box is quiet (`cat /proc/loadavg` ≲ 6-8; `pgrep -x kicad-cli` empty). Don't wrap in `timeout`;
  don't edit product files while it runs (~55 min).
- Known-benign train reds: `test_emit_golden_fast[<corpus-fx>]` FAILs at the `.canon.sch`-existence
  assert for the ~21 non-golden corpus fixtures — PRE-EXISTING, not from `aa0052c9`. The 17 real
  committed goldens must PASS. A byte-mismatch fails at the compare assert, not the existence one.
- **On a clean train → `git push origin greenfield-sch-motifs`** (pushes all 4). User asked to push.

## What shipped / was learned (2026-07-01 session)

- **`aa0052c9` (floor 76→75):** `_annotation_overrides` judged a Reference "clear" with the narrow
  `abox`; the scorer's faithful box flags a ≥0.5 mm² `annotation_over_foreign_body` the early-out
  missed. `ref_faithful_escape` moves such a Reference to the first HARD-clear ring — FOREIGN-BODY
  fire only (the placer's label/power boxes diverge from the scorer → broadening churns goldens).
- **Re-score annotation escape (label/power caption defects) — NEGATIVE (`5584be88`).** A score-gated
  `glue._run_once` pass scores the INTERMEDIATE geometry, not the `serialize_to_file` FINAL frame
  (destack + relocate_crossing_stubs + center). Goldens clean on the final frame churn from phantom
  intermediate-frame dirties. A working version must score the final frame (deepcopy geometry + full
  serialize per trial). LESSON: a score-gated geometry pass must score the SAME frame its metric is
  measured on.
- **L5 `wire_through_own_power_body` (42, biggest mass) — PLACEMENT-BOUND (`d7e3634f` + `33934691`).**
  18/42 on committed goldens (lever must be default-OFF combo-gated). Of the 24 non-golden, 9/13
  sampled are ROUTED foreign wires, not own stubs. Two local levers have now FAILED on these: glyph
  relocation (prior `82a6abcc`) and a final-frame wire-bump router (this session, cleared 0/24 — every
  pierce is congested, both bump sides blocked). Needs part relocation (SR-79) or a real obstacle-
  avoiding router; the placer glyph box also diverges from the scorer's (attribute from violation items).

## Remaining frontier (all larger, fresh-session work)

1. **SR-79 part relocation** — the highest-leverage unlock: L5's 42 pierces + the placement-bound
   caption defects (tps546c25 C1, adp5052 R2) are all congestion/placement problems a local lever
   can't touch. Moving the host part gives the glyph + its connections room.
2. **L1 soft** — four_sided_chip's 16 `pin_text_over_pin_text` via the label-placement layer. Soft
   tier; four_sided_chip is a COMMITTED GOLDEN (re-baselines its `.canon.sch` — a real hand-verified
   golden, needs eyeball review, not just floor JSON).
3. **Final-frame re-score annotation escape** — retry the label/power caption defects (tps61088,
   tps65263, tps59124) with deepcopy + full-final-serialize per trial. Bounded payoff (≤3 defects,
   some may be placement-bound); do only if SR-79/L1 aren't preferred.

## Process notes (bit us this session)

- `pkill -f <pattern>` / `pgrep -f <pattern>` SELF-MATCH the launching shell when the pattern text
  appears in its own command line → SIGTERM (exit 144) killed jobs repeatedly. Kill by PID, or use
  `pgrep -x <procname>`.
- Under box contention, single-fixture emits ran 65 s (small) to several min (adp5052); the corpus
  gate train / golden harness need a genuinely quiet box. Validate the FLOOR metric
  (`legibility_floor.tier_lex` over LEGIBILITY_KINDS), not a proxy or the full `lex_tuple`.
- tps59124/tps546c23/tps546c25 legibility counts are PYTHONHASHSEED-nondeterministic — measure
  same-process env-guarded, PYTHONHASHSEED=0 for golden byte checks.
