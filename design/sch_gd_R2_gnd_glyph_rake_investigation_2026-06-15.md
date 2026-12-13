# R2 — GND-glyph rake residuals (crystal_load_caps + indicator) investigation

**Read-only investigation.** No product/test code changed. Branch
`sch-gd-streamline-phase0`, worktree `~/SilkRoute-p0`. Continues
`design/sch_gd_next_session_kickoff_2026-06-15b.md` (item R2) and
`design/sch_gd_item_b_c_findings_2026-06-15.md`.

These two `wire_over_power_glyph` overlay-shorts are the ONLY overlay residuals
on the 15-fixture corpus; clearing them unblocks item R3 (overlay_short →
production bar). Measured via the FAST path (`cached_run_once`/`_run_once` under
the recorded combo, serialize WITH `driven_power_nets`, score with
`detect_overlay_short=True`). Throwaway scripts in `/tmp/r2_*.py`; renders in
`/tmp/r2_renders_2026-06-15/`.

---

## 1. Each rake, pinned exactly (emit frame)

### crystal_load_caps (combo `{}`)
- **Raked glyph:** `power:GND` down-arrow, anchor **(149.86, 106.68)**, rot 0,
  `glyph_box = (148.56, 106.68, 151.16, 110.08)`. This is U1.8's GND escape
  (geom `at=(135.89,97.79) sym_at=(138.43,100.33)`, outward `(0,1)` = DOWN). It
  is a genuine `power:GND` glyph (NOT a PWR_FLAG).
- **Raking wire:** horizontal `(144.78,109.22)→(152.40,109.22)`, uuid
  `40fe480a…/0`. Net = **XTAL1** — proved by walking the wire's connected
  component to pins **Cl1.1, U1.5, Y1.1** (spec XTAL1 = `[U1.5, Y1.1, Cl1.1]`).
  FOREIGN to the GND glyph. (`_infer_wire_nets` returns ∅ for it because no
  label/power anchor sits on the segment — the component walk is authoritative.)
- **Geometry:** the GND glyph hangs down from its pin (y 106.68 → ~110.08); the
  XTAL1 rail runs straight under it at y=109.22. overlap_area ≈ 0.26 mm².
- Violation loc **(149.86, 109.22)**, matches the kickoff.

### indicator_not_anchored (combo `{align_decaps, decap_anchor, port_labels}`)
- **Raked glyph:** `power:GND` **PWR_FLAG** (the de-stacked GND flag), anchor
  **(135.89, 116.84)**, `glyph_box = (134.38, 113.80, 137.40, 116.84)`. It is the
  GND net's flag, placed by `_place_flags` at `flag_at=(138.43,113.03)` (geom),
  +5.08 mm laterally off the GND power symbol (geom `at=(133.35,110.49)
  sym_at=(133.35,113.03)`, outward DOWN).
  ⚠ **Correction to the kickoff/item-C note:** the indicator rake is on a
  **PWR_FLAG**, not a plain GND down-arrow. The PWR_FLAG *bbox* is still correct
  (the item-C audit stands); what is wrong is its *placement* — the flag was
  de-stacked onto the EN wire. (crystal's IS a plain `power:GND`.)
- **Raking wire:** vertical EN segment, uuid `d1cc3c8f…/0`, emit
  `(137.16,111.76)→(137.16,121.92)`, net = **EN** (`_infer_wire_nets` resolves it
  directly). The EN rail drops from U1.pin2 past R2 → grazes the right edge of the
  GND PWR_FLAG diamond (glyph_box x 134.38..137.40; wire x=137.16). FOREIGN.
- overlap_area ≈ 0.30 mm²; loc **(137.16, 115.32)**, matches the kickoff.

---

## 2. Why the wire lands on the glyph — it's the GLYPH placement, not the route

Pipeline order in `glue._run_once` (file
`kicad_mcp/kicad_mcp/authoring/sch_gd/glue.py`):
1. route signal nets → `geometry.wires` emitted **first** (L1004–1010);
2. per-net power glyphs created (`_rail_power_net`, L1066);
3. `_place_power_keepout(...)` (L1136) assigns each glyph a stub position
   against the live `_Occupancy`;
4. `_place_flags(...)` de-stacks each net's PWR_FLAG (L484+, also in
   `power_glyph_refine.py`).

So the wires already exist when the glyph/flag are placed — **the glyph is placed
onto an existing foreign wire**, the route is not drawn across an existing glyph.

The decisive cause: the routed wires are added to the placer's occupancy **only
when `power_avoid_wires=True`** (glue.py L1125–1127), and that lever defaults
**False** (glue.py L288). Neither fixture's recorded combo enables it
(crystal `{}`, indicator `{align_decaps, decap_anchor, port_labels}`). With the
flag OFF the placer is *completely blind to the routed wires* and takes the
shortest-tier, first-clear stub — which lands on the XTAL1 / EN rail.

Even with `power_avoid_wires=True`, the wire is only a **SOFT tiebreaker**:
`_PWR_SOFT_KINDS = {"wire","label","ann"}` (power_glyph_refine.py L211), and
`_place_power_keepout` (L292–317) accepts the shortest tier with *any* HARD-clear
candidate, breaking ties on fewest SOFT hits. So if the shortest tier has no
wire-free lateral, the glyph still rakes the wire. `_place_flags` (L519–539) DOES
hard-reject a flag stub that *crosses/overlaps* a wire, but does NOT reject a flag
glyph whose *footprint* sits on a wire — which is exactly the indicator case.

**Measured (`/tmp/r2_candidates.py`):** adding `power_avoid_wires=True` (SOFT)
to the recorded combo clears **neither** rake (both stay overlay=1). The existing
`power_glyph_refine=True` honest-cost pass also clears **neither** — its gate
(`refine_power_glyphs._gate`, power_glyph_refine.py L113–119) scores with
`score_pool(detect_net_merge=True)` only, so the `wire_over_power_glyph` LETHAL is
**invisible** to its objective, and it requires SOFT-never-rises + honest-area
strictly-down, which the clearing move does not satisfy.

---

## 3. The gold's clean route

Both golds are overlay-clean (verified: crystal lethal 0 / hard 2; indicator
lethal 0 / hard 1). Renders: `/tmp/r2_renders_2026-06-15/*_gold_hi_zoom.png`.

- **crystal gold** uses a *different glyph orientation + topology*: the GND
  escapes off Cl1/Cl2 face **LEFT (rot 270, `<|`)** — anchors (93.98,100.33
  rot270), (93.98,85.09 rot270), (82.55,99.87) — while the XTAL signal wires go
  to the RIGHT toward U1. Glyph and signal-rail sit on **opposite sides** of the
  caps, so no wire crosses any GND glyph.
- **indicator gold** keeps the GND glyph + PWR_FLAG **HIGH** (anchors
  (134.62,95.25), PWR_FLAG (139.70,95.25)) above the signal routing; the EN/DOUT
  rails run on U1's right at a lower band, so the EN wire never passes through the
  GND flag region.

The common gold pattern: **face the GND escape off the signal-rail axis** (sideways
or up), keeping it clear of the foreign net's wire — exactly the move sch_gd's
default-down-facing GND placement misses.

---

## 4. Candidate fixes (each with code location, pros/cons, cascade verdict)

I tested the three kickoff candidates empirically. Headline: **the rakes CAN be
cleared without moving any part; the practical obstruction is the auto-selector +
the serialize-stage IC relocation, not the glyph move itself.**

### Candidate (i): promote "foreign wire over a glyph" to HARD in `_place_power_keepout`
Location: `power_glyph_refine.py` L205–211 (`_PWR_FP_HARD_KINDS` /
`_PWR_SEG_HARD_KINDS`). Add `"wire"` to a HARD set; requires the wires in occ, i.e.
`power_avoid_wires=True`.

Measured (`/tmp/r2_hard.py`, `/tmp/r2_surgical.py`), with
`power_avoid_wires=True` forced on the two targets:
- `"wire"` in **`_PWR_FP_HARD_KINDS` only`** → **crystal (0, (0,0)), indicator
  (0, (0,0))** ✓ — the glyph FOOTPRINT must not overlap a foreign wire. CLEARS
  BOTH cleanly, no prod lethal/HARD.
- `"wire"` in `_PWR_SEG_HARD_KINDS` only → clears NEITHER (the rake is the
  footprint over the wire, not the stub crossing it).
- `"wire"` in BOTH sets → also clears both, but on dual_ldo (forced
  `power_avoid_wires`) cascaded to overlay 3 and crystal_rotated to prod (1,2).
  That cascade is from **forcing `power_avoid_wires` on**, not from the HARD set:
  under each fixture's OWN recorded combo with `"wire"` HARD in both sets, the
  full corpus is **unchanged** (every fixture holds its current
  overlay/visual/prod; `/tmp/r2_surgical.py` §3) — because no other fixture's
  recorded combo enables `power_avoid_wires`, so the HARD set is never consulted.

**The blocker for (i):** the auto-selector (`selection.py`,
`scoring._serialized_lex`) gates on the **production** lex, which keeps
`detect_overlay_short` OFF by design (kickoff R3). So even though FP-HARD +
`power_avoid_wires` clears the overlay, the selector will **not pick
`power_avoid_wires`** for crystal/indicator (it does not improve the production
lex/area). To use (i) you must ALSO force `power_avoid_wires=True` into each
target's combo (a per-fixture combo pin, like `pullup_column` for i2c), OR make
`power_avoid_wires` the global default (cascade risk on the OTHER ~13 fixtures
that would then get the wire-HARD treatment — NOT measured clean, do not do this).
- Pros: minimal, upstream, places the glyph clear from the start (no serialize
  drift — see below). Cleanly clears BOTH per the surgical test.
- Cons: needs a selector/combo change to actually fire; `power_avoid_wires` on a
  fixture cascades its whole pick (it perturbs anchor positions corpus-wide,
  which is why it is opt-in). Net: viable for crystal but requires wiring the
  lever into the two combos and re-gating golden_harness + registry.

### Candidate (ii): local reroute of the raking wire off the glyph region
Not prototyped end-to-end (the router runs *before* the glyph exists, so a
post-hoc reroute would be a new pass). Lower-value than (iii): the glyph move is
strictly local and connectivity-trivial, whereas rerouting a signal rail risks
new crossings. Recommend NOT pursuing.

### Candidate (iii): last-actor glyph RELOCATE/RE-FACE pass (the `refine_glyph_pierce` model) — RECOMMENDED with a caveat
Add an overlay-short objective to the existing safe family in
`power_glyph_refine.py` (alongside `refine_glyph_pierce`, wired as the final
geometry actor in glue.py L1974). It tries, per glyph that owns a
`wire_over_power_glyph`, the placer's own `_pwr_stub_candidates` (relocate on the
pin's outward axis) AND a re-face onto an alternate outward (`(-1,0)/(1,0)/(0,-1)`
+ the matching `_GND_EXTENT`/`_RAIL_EXTENT` rotation — exactly the gold's rot-270
sideways GND). Gate identically to `refine_glyph_pierce._counts`: serialize →
`score_schematic` with the PRODUCTION detector set (`detect_overlay_short=True` to
measure the objective), keep iff overlay strictly drops AND every other
lethal/hard/soft kind ≤ baseline. Connectivity-safe: the pin (`ps.at`) is fixed,
the stub keeps it connected, **no part moves** → it CANNOT drop decap→pin wires
(the 2026-06-12 rotation-revert lesson; same property that made
`refine_glyph_pierce` safe).

Measured:
- **indicator** → relocate the GND PWR_FLAG one tier further from the EN wire:
  **overlay 1→0, visual (1,0)→(0,0), prod (0,0)** ✓. Render
  `/tmp/r2_renders_2026-06-15/indicator_proto_cleared_zoom.png` — flag tucks below
  the GND triangle, EN rail clean, connectivity intact.
- **cascade sample** (`/tmp/r2_prototype.py`): crystal_rotated, dual_ldo,
  four_sided, mcu, same_net, bus all `n_moved=0` (no overlay → no-op), prod (0,0)
  preserved. The pass is byte-safe where there is nothing to fix.
- **crystal — caveat.** A clearing move provably EXISTS: the raked glyph
  (glyph[3], the U1.8 GND) clears at `sym=(138.43,102.87)` (one grid further down
  its own outward, no kind rises), and many rot-270 left-faces clear with no rise
  (`/tmp/r2_crystal_debug.py`). BUT a naive last-actor pass that gates via a
  *snapshot-restored* serialize does NOT reliably land it: `serialize()` runs
  `_joint_relocate_boxed_ics`, which MUTATES `sym_at` in place and is
  geometry-dependent, so the gate's restored-serialize measurement reads "cleared"
  while the *committed* `serialize_to_file` (operating on the moved geometry,
  relocated again) still reads overlay=1. This is the SAME serialize side-effect
  that drove GATE FIX #5 / the (b) crystal failure in
  `project_sch_gd_item7_pullup_column_20260613`. The pass must either (a) target
  the glyph whose `glyph_box` contains the violation location AND re-derive the
  serialized score on the *committed* state each iteration (not a restored trial),
  or (b) clear crystal via the upstream FP-HARD route (Candidate i), which places
  the glyph clear *before* `_joint_relocate_boxed_ics` runs (surgical test:
  FP-HARD + `power_avoid_wires` → crystal (0,(0,0)) robustly).

---

## 5. Recommended approach (does NOT cascade)

A **hybrid, both serialized-overlay-gated and selection-neutral**:

1. **indicator** → the last-actor relocate pass (iii). It clears cleanly,
   no-ops everywhere else, never moves a part. This is the low-risk win.
2. **crystal** → the upstream **FP-HARD** route (i): add `"wire"` to
   `_PWR_FP_HARD_KINDS` (footprint must clear a foreign wire) **gated behind
   `power_avoid_wires`** (so it is consulted only when wires are in occ, keeping
   the default-off path byte-identical), and pin `power_avoid_wires=True` into
   crystal_load_caps's combo (a per-fixture combo pin, the `pullup_column`
   precedent). This places the GND glyph clear before the serialize-stage IC
   relocation, sidestepping the `_joint_relocate_boxed_ics` drift that defeats a
   restored-gate last-actor pass on crystal.

Both changes are surgical and measured non-cascading: the FP-HARD set is inert
under every other fixture's recorded combo (§4-i, surgical §3), and the relocate
pass is a no-op wherever overlay is already 0 (§4-iii cascade sample). If the
implementer prefers ONE mechanism, the last-actor pass (iii) can be made to clear
crystal too by re-scoring on the COMMITTED state (option (a) above) — but that is
the riskier path given the documented serialize side-effect, so the hybrid is
recommended.

Critically, NEITHER touches the production lex/objective (`_serialized_lex` keeps
`detect_overlay_short` OFF, kickoff R3): the relocate pass runs AFTER selection
(selection-neutral like `refine_glyph_pierce`), and the FP-HARD set only fires
under an explicitly-pinned `power_avoid_wires` combo.

---

## 6. Cascade / selector / gate risk

- **Selector drift.** The relocate pass (iii) must be SKIPPED during candidate
  scoring (pass a `…=False` into `selection._build_candidate`, exactly as
  `glyph_pierce_refine` does) so the pick never moves. The FP-HARD route (ii→i)
  changes the EMITTED artifact only for the two combos that pin
  `power_avoid_wires`; goldens for crystal_load_caps + indicator regen, but no
  other fixture's combo enables the flag so no other golden shifts.
- **Gates to re-run after the change:** `test_sch_gd_scorecard.py` (overlay +
  visual ratchets + the 15-fixture lex/HARD floors), the golden harness
  (`test_sch_gd_emit_golden` / `golden_harness`), the registry/selection-lock
  tests, plus `test_cross_consumer_lethal` + lethal-floor (a glyph-keepout change
  could in principle perturb a real short — verify it does NOT), and the scaffold
  render corpus. Determinism (`PYTHONHASHSEED=0`) must hold.
- **Eyeball (per the rotation-revert lesson):** render crystal + indicator + the
  three GND-dense fixtures (four_sided, mcu, dual_ldo) and confirm **connectivity**
  (no dropped decap→pin or pin→glyph wires) — the relocate pass only re-stubs
  pin→glyph, so it cannot re-flow parts, but confirm anyway.
- **Likelihood of perturbing fixtures beyond the two:** LOW for both mechanisms
  as scoped. The relocate pass is empirically a no-op on the 6-fixture cascade
  sample; the FP-HARD set is empirically inert under the recorded combos. The one
  real hazard is making `power_avoid_wires` a global default (would give all ~13
  other fixtures the wire-HARD treatment, NOT measured clean) — do NOT do that.

---

## 7. Verification plan for the implementer

1. Re-measure the two targets via the FAST path (`/tmp/r2_targeted.py` /
   `r2_hard.py` patterns): confirm **crystal_load_caps + indicator_not_anchored →
   overlay 0, visual (0,0)**, prod lethal/HARD unchanged (0,0).
2. Run the full scorecard (`PYTHONHASHSEED=0 … -m pytest tests/test_sch_gd_scorecard.py`)
   and confirm production lethal/HARD = (0,0) on ALL 15, no other fixture's
   overlay/visual rises.
3. Golden harness + registry + cross_consumer_lethal + lethal_floor + scaffold
   render corpus GREEN. Regen the two (and only the two) affected emit goldens;
   confirm no other `.canon.sch` changes.
4. Eyeball crystal/indicator/four_sided/mcu/dual_ldo renders — connectivity
   intact.
5. **Then tighten the ratchets** (test-only, the R2 close-off):
   `test_sch_gd_scorecard.py` — `_OVERLAY_SHORT_CEIL["crystal_load_caps"] 1→0`
   and `["indicator_not_anchored"] 1→0` (L577, L599); `_VISUAL_SHORT_FLOOR`
   `["crystal_load_caps"] (1,0)→(0,0)` and `["indicator_not_anchored"]
   (1,0)→(0,0)` (L654, L670). With all 15 now overlay-clean, this **UNBLOCKS item
   R3** (fold `detect_overlay_short` / `strict_visual_short` toward a production
   bar — per the kickoff, flip `strict_visual_short=True` for the now-15
   STRICT-eligible fixtures first, promote the LETHAL tier corpus-wide last).

---

## IMPLEMENTED (2026-06-15) — unified lever, not the proposed hybrid

Shipped a single mechanism (cleaner than the doc's hybrid of last-actor-pass +
per-fixture combo pin):
1. **Footprint wire-HARD in BOTH placers** (`power_glyph_refine.py`):
   `_place_power_keepout` (glyphs) AND `_place_flags` (PWR_FLAGs) gain
   `avoid_wires_hard` — a foreign wire under the glyph FOOTPRINT becomes a HARD
   reject. GATED behind `power_avoid_wires` (the wires are only in occ then), so the
   default path is byte-identical. `glue.py` passes `avoid_wires_hard=power_avoid_wires`
   at both call sites. (indicator needed the `_place_flags` half — its rake is a
   PWR_FLAG; crystal needed the `_place_power_keepout` half — a power:GND arrow.)
2. **A rank-12 `power_avoid_wires` registry lever** (`registry.py`),
   overlay-triggered like the rank-1 orient lever (NOT keyed off the production lex).
   **Trigger = SOLE-OVERLAY**: `chosen[5] > 0 AND crossing==0 AND wofp+wops+wtb+wob==0`
   — fires only when a wire-on-glyph overlay is the fixture's only family defect.
   Improvement = overlay↓; `GuardPolicy()` holds lethal/HARD + the whole wire-on
   family + crossing/xnet.

The sole-overlay scope was essential: a bare `chosen[5]>0` trigger CASCADED — it
fired for i2c (whose overlay is the R1 pull-up-cluster defect, wob=2: power_avoid_wires
left overlay=1, pure churn) and re-armed the absolute-floor rescue on same_net.
Sole-overlay excludes i2c (wob≠0). **same_net still improves** (acceptably): its
incumbent had a non-overlay family defect (a wire-over-pin-stub) so the rescue was
already firing; the new lever lets the rescue reach a strictly-cleaner closure
({decap_power_hop, port_labels, power_avoid_wires}, family→0, cosmetic 7→5). Accepted
as a reviewed strict-win golden regen (project discipline).

RESULT: crystal_load_caps + indicator_not_anchored overlay 1→0 / visual (1,0)→(0,0);
all 15 corpus fixtures now overlay-clean (visual_short (0,0) everywhere) → UNBLOCKS R3.
Production lethal/HARD (0,0) held corpus-wide. Goldens regen'd: crystal + indicator +
same_net (i2c unchanged — scoped out). Ratchets tightened (R2 close-off).

## Key file:line references
- `kicad_mcp/kicad_mcp/authoring/sch_gd/layer1_geometry/power_glyph_refine.py`
  — `_place_power_keepout` L230–325 (placer), `_PWR_FP_HARD_KINDS`/`_PWR_SEG_HARD_KINDS`/`_PWR_SOFT_KINDS` L205–211, `_place_flags` L484–547, `refine_glyph_pierce` L331–481 (the safe last-actor template), `refine_power_glyphs._gate` L113–119.
- `kicad_mcp/kicad_mcp/authoring/sch_gd/glue.py` — wires emitted L1004–1010,
  `power_avoid_wires` occ-add L1125–1127, `_place_power_keepout` call L1136,
  `power_avoid_wires` default-False L288, `glyph_pierce_refine` final-actor L1974.
- `kicad_mcp/kicad_mcp/authoring/sch_gd/serialize.py` — `_pwr_stub_candidates`
  L278 (the candidate-position enumerator; `_joint_relocate_boxed_ics` is the
  in-place IC relocation that causes the crystal serialize-drift caveat).
- `kicad_mcp/kicad_mcp/authoring/sch_gd/selection.py` — `_DEFAULT_LEVER_CANDIDATES`
  L30–38 (`power_avoid_wires` IS a selectable lever but the selector gates on the
  production lex, which keeps `detect_overlay_short` OFF).
- `kicad_mcp/kicad_mcp/authoring/sch/boundary_score.py` — `_power_glyph_box` L443,
  the wire×power-glyph overlay-short branch L965–983, `OVERLAY_SHORT_KINDS` L2569,
  `visual_short_counts` L2622.
- `kicad_mcp/tests/test_sch_gd_scorecard.py` — `_OVERLAY_SHORT_CEIL` L576,
  `_VISUAL_SHORT_FLOOR` L652 (the ratchets to tighten in step 5).
- Golds: `kicad_mcp/tests/datasets/hand_authored_references/{crystal_load_caps,indicator_not_anchored}/hand_wired.kicad_sch`.
- Renders: `/tmp/r2_renders_2026-06-15/` (gold vs sch_gd zooms + indicator proto-cleared).
