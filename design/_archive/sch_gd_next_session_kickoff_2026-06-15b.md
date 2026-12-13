# sch_gd writer-improvement — next-session kickoff (2026-06-15b)

**For:** a fresh agent continuing schematic-writer quality work on
`sch-gd-streamline-phase0`. Delta since `design/sch_gd_next_session_kickoff_2026-06-15.md`
(items A/C closed below). Findings: `design/sch_gd_item_b_c_findings_2026-06-15.md`.
Session memory: `project_sch_gd_item7_pullup_column_20260613.md` (read the tail — the
2026-06-15 sections cover this arc). Predecessor item list still canonical:
`design/sch_gd_next_session_kickoff_2026-06-13.md`.

## Where things stand (all on `sch-gd-streamline-phase0`, PUSHED, PR SR-61 OPEN)

Branch chain (now 5 ahead of origin/main, **pushed** through `7c35443`):

    …a5b88db (net-aware exemptions + same_net promote)
       → a4f110d  scorecard: ratchet down crystal_rotated + dual_ldo overlay/visual floors (item C)
       → 7c35443  promote regulator_with_fb_and_indicator (15th gold fixture) (item A)

**Corpus = 15 gold fixtures.** Production lethal/HARD = (0,0) on all 15. Full
scorecard gate GREEN (172 passed). Branch is 2 commits behind origin/main (the KRT
submodule merge — low sch_gd-geometry risk, but run golden_harness + faithfulness
FIRST after a main sync per the standing rule).

**Env footgun (unchanged):** worktree `~/SilkRoute-p0` has NO own `.venv`.
The shared MAIN-checkout venv's editable MAPPING
(`.venv/lib/python3.12/site-packages/__editable___kicad_mcp_0_0_1_finder.py`, line 9)
must be temporarily repointed to `…-p0/kicad_mcp/kicad_mcp` to test p0 code, then
RESTORED. Run `PYTHONHASHSEED=0 <main-venv>/bin/python -m pytest …` from the p0 dir.

**FAST RE-MEASURE (use this — the full auto-select sweep is ~25-33 min/corpus).**
Emit each fixture under its RECORDED combo (`<fx>.combo.json` in
`tests/goldens/sch_gd_emit/`) via `emit_cache.cached_run_once(spec, combo)` (~1-9 s),
then score with the scorecard's OWN fns `_overlay_short_count`/`_visual_short_count`/
`_lethal_wire_count`. ⚠ they MUST serialize WITH `driven_power_nets` — a bare
`serialize()`/`golden._serialize` fabricates PHANTOM overlay-shorts (bq reads 2 vs 0).
See the findings doc for the exact snippet.

## DONE this arc (committed + pushed, gate GREEN each)

- **Item C** (`a4f110d`): re-measured the overlay floor after the a5b88db net-aware
  exemptions and ratcheted down two ceilings that had been passing unlocked —
  `crystal_rotated` overlay 1→0 / visual (1,1)→(0,0), `dual_ldo_power_tree` overlay
  1→0 / visual (1,0)→(0,0). Both now STRICT-eligible. Test-only; no emit/golden change.
- **Item A** (`7c35443`): promoted **regulator_with_fb_and_indicator** (15th fixture).
  User removed the VOUT power glyph from the gold (not in the original design; it was
  the lone wire_over_power_glyph). Gold now (0,1,9,1) clean; sch_gd output (0,0,11,5)
  already clears every absolute invariant.
- **PWR_FLAG bbox** (user-flagged): audited — handling is CORRECT (offset diamond
  special-cased; zero body-overlaps across all 15 golds; the 2 output overlay residuals
  are GND-glyph rakes, not PWR_FLAG). The "overlay" the user saw was KiCad's GUI
  selection box (includes the hidden Value field). No code change.

## What's next — research items + how to PARALLELIZE them

Two genuinely independent research workstreams remain (R1, R2). Per the house rule —
**parallelize INVESTIGATION (read-only agents, one findings doc each); SERIALIZE the
geometry IMPLEMENTATION** (shared goldens + battery + per-fixture eyeball; two emit
changes in flight will conflict on goldens AND cascade through the lever selector).

### R1 — i2c (16th fixture): pull-up column to the pin-facing side
The ONLY held-out fixture. sch_gd output is production-clean (0,0,5,8) but has
overlay=1 + **wire_body=(0,2)** → breaches the absolute `_WIRE_BODY_FLOOR`. ROOT
(rendered): U1's signal pins face LEFT but `pullup_column` pins the SPEC SEED, which
places R1/R2 BODY-SIDE (right) → SDA crosses U1's body (won 2.54mm) + grazes R1
(won 1.02mm). The GOLD places the pull-ups PIN-SIDE: each signal pin's wire extends
into free space and the pull-up drops onto it from above. FIX = `pullup_column` (or a
new lane-arbiter step) must MIRROR/RELOCATE the column to the IC's pin-facing side,
each R dropping onto its signal pin's outward rail — not merely pin the body-side seed.
Then promote (add `_FIXTURES`/`_HAND_GOLD`/`_GD_FLOOR`/`_VISUAL_SHORT_FLOOR`).
Render: `/tmp/i2c_sch_gd_output.png` (bad) vs `/tmp/i2c_gold.png` (target).

### R2 — ① GND-glyph rake residuals (crystal_load_caps + indicator, overlay=1 each)
Both carry a `wire_over_power_glyph` where a foreign-net wire rakes a **GND** glyph (NOT
PWR_FLAG — bbox is correct). This is the item-① / glyph-keepout family. A keepout or
escape-reroute that moves the raking wire (or the GND glyph) off the glyph region,
WITHOUT cascading the layout (the rotation-revert lesson — eyeball CONNECTIVITY), drives
both to 0. Producers to study: `power_glyph_refine` (`_place_power_keepout` still treats
a foreign wire over a glyph as a SOFT tiebreaker), `_place_flags`, the escape router.

### R3 — overlay_short → production (SEQUENTIAL, gated on R2)
Once R2 lands and the corpus is overlay-clean on all 15 (crystal_load_caps + indicator
→ 0), reconsider folding `detect_overlay_short` into the production objective. NOTE the
deliberate design constraint: `scoring._serialized_lex` keeps it OFF so an overlay
reduction can't override the honest-area anti-sprawl objective. The lighter, safe step
first: flip `strict_visual_short=True` in the build-time emit-block for the now-13
STRICT-eligible fixtures (everything at `_VISUAL_SHORT_FLOOR (0,0)`), then promote the
LETHAL tier corpus-wide only when ALL 15 are (0,0).

### Parallelization plan (concrete)
1. **Fan out 2 read-only investigation agents in parallel** (Explore/general-purpose),
   each producing ONE findings doc:
   - Agent-R1: i2c pull-up pin-side relocation — the exact geometry transform, where in
     `lane_arbiter.py` / `glue.py::_run_once(pullup_column=…)` it slots, the gold's
     pin-side column coords, candidate approaches (mirror the seed column across U1's
     pin axis vs derive from pin rows), and the cascade/selector risks.
   - Agent-R2: crystal_load_caps + indicator GND-glyph rake — which wire/segment rakes
     which GND glyph (coords), why the escape router routes it there, whether a keepout
     or a local reroute clears it without re-placing neighbours, the gold's clean route.
2. **Implement SERIALLY** (one geometry change → gate (scorecard + golden + registry) →
   render + eyeball CONNECTIVITY → commit; then the next). R1 and R2 touch different code
   paths but BOTH shift goldens/selection, so do not run two emit changes concurrently.
3. R3 is pure-sequential after R2.

Worktree note: investigation agents are read-only so they can share the tree; do NOT
give them worktree isolation that branches from a stale base (see
[[worktree_agents_stale_base]]).

## Investigation results (2026-06-15) — R1 + R2 scoped, ready to implement

Two read-only investigation agents ran; full docs:
`design/sch_gd_R1_i2c_pullup_pinside_investigation_2026-06-15.md` and
`design/sch_gd_R2_gnd_glyph_rake_investigation_2026-06-15.md`.

**R1 — VERDICT: implementable, real geometry work.** The ⑦ "re-cross" fear is
REFUTED: SDA/SCL/INT are wire-rendered ports (`port_label.py:355` keys the label
off the signal wire's far endpoint, NOT U1's pin), so moving the pull-ups left
moves the ports left too — the gold (ports + pull-ups both left, lex (0,0,5,1),
wire_body (0,0)) is the existence proof. RECOMMENDED = approach (b): a
relocate-then-pin in the `pullup_column` path (`glue.py:550-562`) that reproduces
the gold's **diagonally-staggered** pin-side drop (each R on its signal pin's
outward rail, stepped outboard so no two share a vertical lane, own +3V3 glyph
above). Measured: `{port_labels, pin_anchor}` already gets the SIDE right
(wire_body→(0,0)) but as a tight single-x column regresses to (4,2,7,6) — 3
`wire_over_pin_stub` + 1 crossing — because it lacks the stagger + a U1-distance
term. So `_snap_signal_resistors` (`placement.py:346`) is the starting primitive;
add stagger + spacing. Risk: shifts i2c's serialized lex → guard the other 3
pull-up fans stay byte-identical + full gate + eyeball.

**R2 — VERDICT: implementable, hybrid non-cascading fix.** Correction to the note
above: crystal's rake IS a plain `power:GND` arrow, but **indicator's rake is on a
`PWR_FLAG`** — its bbox is fine (per the audit), its PLACEMENT lands on the EN
wire. Root cause for both = GLYPH PLACEMENT, not routing: wires emit before glyphs
and `_place_power_keepout` only consults wires under `power_avoid_wires=True`
(default OFF) and even then as a SOFT tiebreaker. RECOMMENDED hybrid: (indicator) a
last-actor relocate/re-face pass on the `refine_glyph_pierce` model
(selection-neutral, never moves a part) — clears it cleanly, no-ops elsewhere;
(crystal) add `"wire"` to `_PWR_FP_HARD_KINDS` GATED behind `power_avoid_wires`,
and pin `power_avoid_wires=True` into crystal_load_caps's combo (the per-fixture
combo-pin precedent) — places the glyph clear BEFORE serialize's in-place
`_joint_relocate_boxed_ics` drift (the GATE FIX #5 hazard that defeats a naive
last-actor gate on crystal). Do NOT make `power_avoid_wires` global (cascades the
other ~13). Then tighten `_OVERLAY_SHORT_CEIL` 1→0 + `_VISUAL_SHORT_FLOOR`
(1,0)→(0,0) for both → UNBLOCKS R3.

**R2 — DONE (2026-06-15).** Implemented as a unified mechanism (cleaner than the
proposed hybrid): footprint wire-HARD in `_place_power_keepout` + `_place_flags`
(gated behind `power_avoid_wires`) + a rank-12 `power_avoid_wires` registry lever
with a SOLE-OVERLAY trigger. crystal_load_caps + indicator overlay 1→0 / visual
(1,0)→(0,0); ALL 15 corpus fixtures now overlay-clean → **R3 UNBLOCKED**. i2c scoped
out (R1's domain); same_net incidentally improved (rescue found a cleaner closure).
Full record + the cascade lesson: `sch_gd_R2_gnd_glyph_rake_investigation_2026-06-15.md`
§IMPLEMENTED. Gate green (the lone scaffold determinism timeout was environmental —
the 3 changed fixtures verified byte-identical across seeds). R1 still TODO.

**Sequencing:** R1 and R2 are independent but BOTH shift goldens/selection, so
implement SERIALLY (gate + eyeball + commit each). R2 is the lower-risk, smaller
win (surgical glyph placement, unblocks R3); R1 is the larger geometry slice (the
16th fixture). Either order; R3 is sequential after R2.

## Loose ends
- PR SR-61 — now carries items C + A (+ the prior arc). Sync to main before merge; run
  golden_harness + faithfulness post-sync; update the PR description (still names the
  earlier glyph-pierce work).
- Renders this arc: `kicad_mcp/renders/streamline/corpus-20260615-regulator-promote-itemC/`
  (full 15-fixture corpus + DIAG.md). i2c before/after: `/tmp/i2c_sch_gd_output.png`,
  `/tmp/i2c_gold.png`.
