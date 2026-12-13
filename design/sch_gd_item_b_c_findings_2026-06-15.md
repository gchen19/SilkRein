# sch_gd 2026-06-15 session — items C (shipped) + A/B (diagnosed)

Continues `design/sch_gd_next_session_kickoff_2026-06-15.md`. All on
`sch-gd-streamline-phase0`. Venv footgun handled by repointing the shared
editable mapping to `…-p0` for the session (restored after).

## Measurement method (FAST — use this, not the 25-min auto-select sweep)

The full `run_on_spec` auto-select sweep over the corpus is ~25 min (the lever
selector is O(N²) per fixture). To re-measure overlay/visual/wire_body floors
fast, emit each fixture under its RECORDED combo and score with the scorecard's
own metric fns:

```python
from kicad_mcp.authoring.sch_gd.verification import golden as G
from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
from kicad_mcp.authoring.sch_gd.scorecard import (
    _overlay_short_count, _visual_short_count, _lethal_wire_count)
combo = json.loads((G.GOLDEN_DIR / f"{fx}.combo.json").read_text())["combo"]
res = cached_run_once(G.load_spec(fx), combo)        # ~1-9 s
ov = _overlay_short_count(res, circuit)              # == scorecard power stage
```

⚠ **Must serialize WITH `driven_power_nets`.** The scorecard fns do; a bare
`serialize`/`golden._serialize` (center+relocate, no driven_power_nets) FABRICATES
phantom overlay-shorts (bq25622 reads 2 instead of 0). Always go through the
scorecard fns or pass `driven_power_nets=res.driven_power_nets`.

## C — overlay_short floor re-measured (SHIPPED: 2 ceilings tightened)

The net-aware exemptions (`a5b88db`) SILENTLY cleared two residuals; the ratchet
tests only check `got <= ceil`, so the drops passed unlocked. Re-measured on the
faithful artifact (authoritative `run_on_spec` path, matches the scorecard test):

| fixture            | overlay was→now | visual was→now | action |
|--------------------|-----------------|----------------|--------|
| crystal_rotated    | 1 → **0**       | (1,1) → **(0,0)** | ceiling↓, STRICT-eligible |
| dual_ldo_power_tree| 1 → **0**       | (1,0) → **(0,0)** | ceiling↓, STRICT-eligible |
| crystal_load_caps  | 1 (held)        | (1,0) (held)   | genuine residual |
| indicator_not_anchored | 1 (held)    | (1,0) (held)   | genuine residual |
| all others (10)    | 0               | (0,0)          | unchanged |

Edit: `test_sch_gd_scorecard.py` `_OVERLAY_SHORT_CEIL` (crystal_rotated/dual_ldo
→ 0) + `_VISUAL_SHORT_FLOOR` (→ (0,0)). TEST-ONLY change, no product/emit/golden
change. Production lethal/HARD = (0,0) on all 14 (unchanged).

**overlay_short NOT promoted to production lex.** Two reasons: (1) the corpus is
NOT clean — crystal_load_caps + indicator still carry a genuine overlay=1 (the
①/glyph-keepout family); (2) `scoring._serialized_lex` deliberately keeps
`detect_overlay_short` OFF so an overlay reduction can't override the honest-area
anti-sprawl objective (documented design choice). The visual-short family stays a
SEPARATE monotone ratchet. Promotion remains blocked on the 2 residuals.

## A — regulator_with_fb_and_indicator (15th fixture): ONE user nudge away

- sch_gd OUTPUT is ALREADY clean: prod_lex (0,0,11,5), overlay 0, visual (0,0),
  wire_body (0,0). It clears every absolute invariant. **No emit work needed.**
- The ONLY blocker is the GOLD `hand_wired.kicad_sch`: it has 1 genuine overlay
  LETHAL — `wire_over_power_glyph` at **(121.92, 100.33)**. The horizontal wire
  `(110.49,100.33)→(138.43,100.33)` runs straight through the **VOUT** power glyph
  (a `power:VDD` symbol relabeled "VOUT" at `(121.92, 102.87)`, pin ≈ (121.92,99.06)).
- FIX (user, in KiCad GUI): nudge that wire off the VOUT glyph, OR move the VOUT
  glyph clear of the wire. Then promote exactly like same_net/#2: measure via the
  scorecard path, add `_FIXTURES` + `_HAND_GOLD` + `_GD_FLOOR (0,0,11,5)` +
  `_VISUAL_SHORT_FLOOR (0,0)` (no overlay/wire_body ceiling needed — output clean),
  re-run scorecard + golden + registry.

## B — i2c_bidir_ports (16th fixture): research-grade (⑦/① lane-arbiter)

- GOLD is clean (lex (0,0,5,1), visual (0,0), wire_body (0,0)).
- sch_gd OUTPUT: prod_lex (0,0,5,8) — production lethal/HARD CLEAN (⑦ resolved by
  pullup_column) — BUT overlay=1 AND **wire_body=(0,2)**, breaching the absolute
  `_WIRE_BODY_FLOOR`. Two blockers, both in the pinned pull-up cluster.
- ROOT CAUSE (rendered /tmp/i2c_sch_gd_output.png vs gold /tmp/i2c_gold.png):
  U1 (Conn_01x05) signal pins 3=SDA/4=SCL face LEFT, but `pullup_column` pins the
  cluster to the SPEC SEED, which places R1/R2 BODY-SIDE (right of U1). So:
    * wire_on_body #1: SDA wire from pin 3 routes RIGHT straight THROUGH U1's
      body to reach R1 (run 2.54mm = full body width);
    * wire_on_body #2: the vertical jog up to R1 grazes R1's body edge (run 1.02mm).
  The GOLD places all pull-ups on the PIN-FACING side (left): each signal pin's
  wire extends LEFT into free space and the pull-up drops onto it from above
  (R1→SDA, R2→SCL, R3→INT, +3V3 glyph atop each). No wire crosses a body.
- FIX = the topology-aware lane-arbiter pass the kickoff ⑦ calls for: place the
  pull-up COLUMN on the IC's pin-facing side, each R dropping onto its signal pin's
  OUTWARD rail (the gold pattern), instead of pinning the body-side spec seed.
  pullup_column today only PINS the seed; it must additionally MIRROR/relocate the
  column to the pin side. Its own slice + full battery + render eyeball. NOT
  attempted this session (matches the kickoff's research-grade ⑦ assessment).

## A — regulator PROMOTED (15th fixture, 2026-06-15)

User removed the VOUT power glyph from the gold (it was not in the original design;
it was the lone `wire_over_power_glyph`). Re-measured: gold now production (0,1,9,1)
— lethal 0, overlay 0, visual (0,0), wire_body 0, cross_net_bridges 0 (the 1 HARD =
annotation_over_foreign_body, within gold tolerance). sch_gd output already clean
(0,0,11,5; overlay/visual/wire_body all 0; on-grid; on-page). Added to `_FIXTURES`
(15) + `_HAND_GOLD (0,1,9,1)/hpwl 314.96` + `_GD_FLOOR (0,0,11,5)` +
`_VISUAL_SHORT_FLOOR (0,0)`. Corpus now 15 gold fixtures; only i2c held out.

## PWR_FLAG bbox concern (user-flagged) — INVESTIGATED, no detector FP

User observed a PWR_FLAG glyph bbox "overlaying" things, suspecting a bbox glitch.
Checked: `label_geometry.bboxes_for_power_symbol_rotations` DOES special-case
PWR_FLAG — the diamond is offset from the anchor (PWR_FLAG_ALONG=3.04,
LATERAL=3.03), and `_power_glyph_box`'s anchor±3.4mm clip keeps it intact. Audited
EVERY PWR_FLAG in all 15 golds (parse-only): bbox is ~3.03×3.04mm, correctly
rotated, and has ZERO body-overlaps anywhere. Gold visual_short=(0,0) corpus-wide
(gate-confirmed). The two OUTPUT overlay residuals (crystal_load_caps, indicator)
are `wire_over_power_glyph` on a **GND** glyph (at-anchor arrow), NOT a PWR_FLAG.
⇒ Our PWR_FLAG bbox handling is correct; no false positives. What was seen
overlaying is almost certainly KiCad's GUI selection box (includes the hidden Value
field, much larger than the glyph), not our detector's bbox.
