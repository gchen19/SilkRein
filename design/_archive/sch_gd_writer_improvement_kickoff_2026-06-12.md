# sch_gd writer improvement — next-session kickoff (2026-06-12, post slices 5+6)

**For:** a fresh-session agent continuing the schematic-writer quality work on
`sch-gd-streamline-phase0` (PR SR-52, MERGEABLE/CLEAN at handoff). Companions:
`sch_gd_phase3_registry_kickoff_2026-06-09.md` (carries the slice 1–6 landing
annotations + both upstream-fallout bisects), `sch_gd_lane_arbiter_handoff_2026-06-09.md`
(the mosfet half is still open), and the session memory
`project_sch_gd_slice5_lane_arbiter_20260612.md`.

## State at handoff (all committed + pushed, `ba48922` HEAD)

Phase 3 is **structurally complete**: the cascade is deleted (slice 6) — the
declarative registry (`registry.py`, 10 levers, rank-as-data) is THE selector,
locked by `test_registry_selects_recorded_combo` (live pick == recorded combo
golden, full corpus) + `test_no_selector_escape_hatch`. The lane arbiter
(slice 5) ships its regulator half: `{align_decaps, pin_anchor, lane_arbiter}`
selected, **through-body family + HARD = 0**, render-verified. Three product
bugs were fixed on the way (opamp port-labels regression, label-slide stub ×
power-glyph overlay LETHAL, port-label pin-text-zone proxy), and the
**eyeball-truth detectors** landed (`ba48922`).

Gate state on HEAD: registry 24 ✓, scorecard+floor+golden-harness 130+1xf ✓,
lever/invariant train 187 ✓, scaffold 221+1xf ✓, score suites 74 ✓. The two
xfails are NAMED: i2c's 2 lethal crossings (floor carrier) and four_sided's
geometry↔artifact faithfulness (t5a fallout, bisected, strict).

## ⭐ THE HEADLINE — the corpus is NOT clean, and now we can prove it

The production lex says HARD-0 corpus-wide. The diag truth flags
(`corpus_render.diagnose` now enables every opt-in detector; **diag lex is a
SUPERSET of production lex — never compare diag-vs-production numbers**) say:

| kind (tier under flags) | corpus count | what it is |
|---|---|---|
| `wire_through_own_power_body` (HARD) | ~~130~~ **41** | wires drawn INTO glyph bodies (see UPDATE below — the 130 was ~70% apex grazes) |
| `pin_text_over_pin_text` (SOFT) | 48 | the QFN16 center text mash (44 on four_sided alone) |
| `annotation_over_annotation` (SOFT) | 12 | ref+value merges ("100nFCvcc"), titles over values |
| `wire_over_power_glyph` (LETHAL) | 3 | foreign-wire overlay shorts (2 on bq!) |

Baseline renders + per-fixture diag: `kicad_mcp/renders/streamline/corpus-20260612-eyeball-truth-diag/`
(DIAG.md is the summary table). User-confirmed by eye on four_sided + crystal_rotated.

> **UPDATE 2026-06-12 (pierce-detector refinement — Slice 1 of item ① DONE):**
> The `detect_glyph_pierce` detector was over-firing. It measured raw box
> overlap, counting any wire on the glyph box's ANCHOR EDGE as a pierce — but
> the anchor sits on a box edge where the triangle/arrow is just an apex POINT;
> the filled body hangs clear on the far side. crystal_rotated's horizontal GND
> approach (wire across the apex, body below) is a **graze, not a pierce** —
> render-confirmed. The detector now measures **penetration into the body
> direction** (the axis-snapped vector anchor→box-centre, where the fill is): a
> real pierce needs `pen > 0.5 mm`. Corpus hits dropped **130 → 41** (artifact)
> / **96 → 27** (in-memory probe) — the 89 dropped were all apex grazes (bq's 7
> → 0, etc.). The 41 survivors are render-confirmed real (four_sided's 9
> lateral-pin glyphs lead: glyph emitted facing DOWN while the pin faces
> sideways, so the stub's vertical final leg runs the full triangle height).
> Detector + helper `_glyph_pierce_run_pen` in `boundary_score.py`; locked by
> `test_wire_grazing_glyph_apex_edge_is_not_a_pierce`. **Opt-in/diag-only — zero
> production-lex change, byte-identical defaults** (verified: nothing in
> glue/scoring/selection/scorecard reads the flag). New baseline render:
> `renders/streamline/corpus-20260612-pierce-refine/`. This is the prerequisite
> for ratcheting (item ③): you can't promote an over-firing detector.
>
> **⛔ Slice 2 ROTATION fix ATTEMPTED 2026-06-13 → REVERTED (regressed four_sided).**
> The rotation fallback (re-face a self-piercing lateral-pin glyph along its
> outward) DID drop the pierce metric (four_sided cosmetic 11→4, pierces 41→28,
> gate train green) BUT made four_sided much worse by EYE: re-facing one glyph
> registers its rotated footprint in the shared occupancy, which cascades — every
> subsequent glyph on the 4-sided chip re-places, the whole layout re-flows, and
> the decap→pin connecting stubs collapse to floating glyph-only connections (4
> connecting wires dropped, 37→33; netlist still equivalent, but it READS
> disconnected). User-rejected. **Classic metric-vs-legibility trap: the
> pierce-count objective rewarded removing wire-through-body ink while the
> connections themselves became illegible — eyeball CONNECTIVITY, not just glyph
> orientation, before trusting a pierce win.** Reverted (commit ce591e6); the
> work is parked on branch `sch-gd-glyph-rotation-wip` (@ dedea3c) for later. A
> real Slice 2 must reorient a glyph WITHOUT re-placing its neighbours or
> disturbing decap wiring (e.g. rotate-in-place at the SAME sym_at, or a strictly
> local single-glyph pass that freezes everything else), and must be
> render-validated per fixture. The detector refinement (Slice 1, committed
> 8bd5fc3) stands. Original plan kept below for reference:
>
> **NEXT (Slice 2 of item ①) — the emitter fix, scoped to 41 real pierces.**
> A placer self-pierce check was PROTOTYPED + MEASURED this session, then
> reverted (poor ROI alone — see below). Keep the mechanism; pair it with glyph
> rotation. Root cause (measured): the generic placer `_place_power_keepout`
> falls from the CLEAN straight stub (lat=0: horizontal stub to a side glyph
> grazes the apex, pen=0) to a LATERAL-fan stub when the straight position
> HARD-collides — and the lateral offset makes the final connecting leg run
> perpendicular, straight through the (vertically-extending, rot-0) body.
>
> - **Self-pierce rejection** (a two-pass candidate loop preferring the shortest
>   NON-piercing tier, `_glyph_pierce_run_pen` against the candidate's own glyph
>   box, legacy fallback when no clean tier exists): measured **27→25 in-memory**,
>   emit-golden blast radius only 3 fixtures (`diff_pair_mirror` 2→0 = the real
>   win; `same_net_doubled_wire` shifts own_stub→flag/rail, net 0; `signal_chain`
>   moves a glyph with NO pierce benefit = pure churn, the cascade trap). Not
>   worth golden-regen + battery for 2 net pierces with 2 churny fixtures — but a
>   correct, no-regression mechanism to re-land alongside rotation.
> - **four_sided's 9 (the bulk) are CONGESTION-BOUND, not stub-bound.** Verified:
>   the clean lat=0 horizontal placement HARD-collides on the dense QFN left
>   edge, so only the piercing lateral stub clears and the fallback keeps it. The
>   real lever is **glyph ROTATION** — rotate a lateral-pin glyph to face its
>   outward (body extends into open space away from the chip, stub stays
>   collinear). Blocked by `rotation_for_outward`'s conservative gate (keeps rot
>   0 for lateral pins to avoid swinging onto adjacent bodies on DENSE GND banks
>   — bq/dual_ldo). Make the gate context-aware: rotate when outward points into
>   clear space (four_sided), keep rot 0 on dense banks. This MOVES GEOMETRY
>   corpus-wide → its own slice, full battery, golden regen + render review.
> - The 4 `rail_foreign`/`rail_same` survivors are routed-wire clips (different
>   producer — route around the glyph box), handle separately.

## Work items, priority order

### ① Glyph-pierce placement fix — 130 sites, the dominant systemic defect
**Root cause (measured, crystal_rotated + four_sided crops):** the power
stub/feeder emitters route the glyph's OWN connection wire through the glyph
body — e.g. the glyph sits above its approach wire so the connection runs the
full triangle height; on four_sided, parallel rail pairs thread straight
through VCC arrows. The overlay-short rule's terminates-at-anchor exemption is
exactly how these arrive, which is why nothing ever fired.
- **Emitters to fix:** `_rail_power_net` (`layer1_geometry/routing.py` ~643,
  `_add_symbol` — feeder glyphs AT pin tips with wires arriving from the wrong
  side), `_place_power_keepout` + stub generation
  (`layer1_geometry/power_glyph_refine.py`), the comb glyph stubs
  (`layer2_templates/comb.py`). Rule: **the connection must approach the
  anchor from the pin side; the glyph body must sit beyond the wire, never
  astride it.** Where no clear side exists (the regulator pin-2 trap: a pin
  squeezed between two same-net wire rows), lengthen the stub past the
  conflict before dropping the glyph.
- **Measure:** `detect_glyph_pierce=True` per fixture; drive 130 → 0 (or a
  small named-carrier list). Then **ratchet**: per-fixture pierce ceilings →
  promote into `_serialized_lex`/floor once the corpus is clean (see ③).
- **Trap:** glyph moves cascade into label-slide/refine geometry (today's
  stub×glyph fix is the guard on one side); run the full battery per slice.

### ② QFN pin-name pile — symbol-geometry-bound, fix at the EMITTER
48 piles; 44 are four_sided's 16 long names overrunning a body sized without
regard to name width. The placer cannot fix text that doesn't fit the body.
Fix in the generic symbol emitter (`phase_10b` symbol path /
`default_symbol_for` sizing): body width/height from `max(len(pin_name))` per
side (mirror `_pin_text_obstacles_by_part`'s text-width formula,
`CHAR_WIDTH_RATIO`). **Trap:** body size changes EVERY fixture's geometry →
corpus-wide golden regen + render review; do it as its own slice with nothing
else moving.

### ③ Promote the truth kinds into the production objective — E2×E5 discipline
Today `detect_annotation_stack` / `detect_pin_text_pile` / `detect_glyph_pierce`
/ `detect_overlay_short` are diag-only. After ① (and ② for the pile), promote
each into `score_schematic` defaults + `_serialized_lex` **one at a time,
measured**: selection shifts must be reviewed combo-golden regens (the slice-6
lock makes accidental drift impossible — a pick change fails
`test_registry_selects_recorded_combo`). The bq 2-LETHAL overlay finding says
`detect_overlay_short` likely promotes first.

### ④ four_sided geometry↔artifact faithfulness (t5a fallout)
Strict xfail in `test_emitted_segments_faithful_to_artifact`. Bisected: 35/35
at `15944e8` (pre-t5a) → 37/36 after `34bf6cb` (PR SR-53's pcb_writer changes);
a 0.24 mm IO1 fragment + off-grid splits (10.79 vs file 10.16/11.43) the
serializer normalizes away. Artifact unaffected. Fix = find what in t5a's
`parse_spec`-adjacent changes shifted sch_gd geometry sub-grid, or normalize
in-memory the way serialize does. Flipping the strict xfail green deletes it.

### ⑤ mosfet lane depth (lane-arbiter second half)
Lever self-gates at 2 lethal (Q1 body crossing + inter-net cross) — selection
unchanged, correct carrier behavior. Needs subsystem-box-aware lane depth: the
drive chain's box must not overlap the mcu box, and the chain wiring must stay
outboard of Q1's pin column. Reuse `arbitrate_lanes`' band walk; the failed
v1–v4 iteration log is in the Phase-3 kickoff slice-5 annotation.

### ⑥ regulator attach_far softs (lane-arbiter cost)
C3/C4 (VOUT bank) land ~95 mm from U1 (max 40/20) because pin-order banding
stacks two chains+gaps above the bottom bank. Ideas measured-not-tried: depth
tiers (banks at pin rows, chains outboard-deeper — watch inter-net crossings
with row wires), or chain compaction. Keep band pin-order (permuting bands
provably crosses attach wires).

### ⑦ i2c_bidir_ports 2-LETHAL carrier
`inter_net_wire_crossing` ×2 at (134.62, 111.76/114.3): pull-up bus wires
cross the sensor's pin escapes. Placement/routing fix (lane-arbiter family —
the pull-up column belongs in a band clear of the escape corridor). Combo
changes won't help (measured in the floor carrier note).

### ⑧ Process (cheap, do first): canonical gate train additions
`test_golden_harness` + `test_sch_gd_port_labels` join the train — BOTH caught
regressions on 2026-06-12 that the train missed (crystal_rotated stale emit
golden; the opamp port-labels silent drop). Codify the train as a script or a
documented pytest invocation list in the kickoff/CLAUDE.md.

### ⑨ Phase-5 selector cost (standing)
One bare `run_on_spec` ≈ 15–18 min on the dense fixture under the registry
sweep (scaffold helper timeout 2400 s measured). Memoization exists per
process; the cost item is the sweep itself.

## Verification ladder + commands

- venv: `~/SilkRoute/kicad_mcp/.venv` (main checkout); worktree
  `~/SilkRoute-p0`, `PYTHONPATH=~/SilkRoute-p0/kicad_mcp`.
- **Train** (run from `kicad_mcp/`): scorecard + floor + golden_harness;
  registry `-m "slow or not slow"` (the slow C-lock/D need the marker
  override); port_labels; the lever/invariant train (pin_anchor, coupled_mirror,
  orient, lane, decoys, input-order, determinism, netlist, foreign_wire);
  scaffold. ~55 min wall in parallel.
- Renders: `python -m kicad_mcp.authoring.sch_gd.verification.corpus_render
  <YYYYMMDD-label>` — diag sidecars now carry the truth flags; date-stamp every
  label (CLAUDE.md rule).
- Golden regen: selection-goldens (combo+canon) via
  `golden.check_selection_golden(fx)` under `SCH_GD_UPDATE_GOLDENS=1` (full
  sweep, slow); emit-only via `golden.check_emit_golden(fx)` (recorded combo,
  fast). The scorecard's update path only rewrites canon under RECORDED combos
  — it can NOT update a changed selection.

## Gotchas (all bitten this session)

- **Don't edit product files while the scaffold suite runs** — its seed
  determinism test spawns fresh interpreters off the live tree mid-suite.
- **`timeout 590` kills the long suites** (orient ~10 min+, faithfulness param
  ~20 min); run them bare in background.
- `... | tail -N` swallows pytest's failure detail AND its exit code — rerun
  the single test for the assertion text.
- The diag lex ≠ production lex (superset by design). Ratchets and goldens
  compare same-flag runs only.
- `_detect_indicator_motif` false-matches through GND rail nets; the arbiter
  uses its own series detector — don't "reuse" the bq-style one for chains.
- Annotations render ROTATED with the part: caption hints that split ref/value
  by ±dy collapse on rot-90/270 parts — split laterally (lane_arbiter.py has
  the pattern).
- Upstream merges can silently shift sch_gd geometry (two bisected cases this
  session: PR SR-51's rotated-osc junction move; PR SR-53's t5a sub-grid drift).
  After any main sync, run golden_harness + the faithfulness params FIRST.
