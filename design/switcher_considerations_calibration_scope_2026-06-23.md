# Scope: switcher golds → calibrated layout_considerations (corpus 3 → 6)

**Date:** 2026-06-23 · **Branch:** pcb-pipeline-dev · **Status:** NEXT-SESSION (scoped, candidates drafted)

## Why

`test_corpus_pipeline.py` runs the datasheet → guidelines → placement pipeline across
all 6 trustworthy golds, but only the 3 **non-switcher** golds (ams1117 / lm2662 /
lmr33630) ship validated `layout_considerations`. The 3 **switcher** golds (bq25622 /
tps25810 / tps61235) currently SKIP stages 2-3. This work transcribes + **calibrates**
their considerations so they validate against their hand golds and join the gate —
and, per the user, **examines how well the generic rules actually apply to switcher
setups** (different packages, currents, inner-layer SW drops, figure-faithful tightness).

## The finding that defines the work (measured this session)

Transcribing with the SAME generic budgets the non-switchers use **fails the sanity
gate** — the hand golds rank low, which (per the scope's "fix the budget, not the
gold" rule) means the budgets need per-part calibration:

| gold | placement_mean (generic) | the LOW rules + cause |
|---|---|---|
| tps25810 | **1.00** ✅ | (load switch — only loop_min + path_short gradeable; both 1.0) |
| bq25622 | **0.674** ❌ | loop_min 0.64, decouple REGN 0.12 / BAT 0.83, isolation SDA 0.63 / SCL 0.45, node_min 0.35 |
| tps61235 | **0.712** ❌ | decouple VIN 0.47 / CC 0.76, isolation FB 0.27 / CC 0.44 |

Root causes (these are the **rule-applicability questions** to answer):

1. **loop_min budget too aggressive for bq.** First-principles `L_max = ring·VIN·t_edge/I`
   = 1.95 nH (VIN 5 V, I 3.2 A, 5 ns, ring 0.25); the hand gold's input loop is 3.36 nH
   (area 12.3 mm² < the 15 good). The 4-layer hand layout physically can't meet 1.95 nH.
   → Either widen `ring_fraction` to the part's real overshoot tolerance, raise
   `loop_inductance_bad_factor`, or fall back to the area band for bq. Decide which is
   first-principles-honest (does a charger's PMID loop really target 25 % overshoot?).
2. **isolation τ (2.0 mm) > the golds' datasheet-faithful clearance.** bq places SDA/SCL
   1.55/1.35 mm from SW; tps61235 FB/CC 1.12/1.33 mm. The figure-faithful hand IS the
   reference → set each `isolation.min_clearance_mm` to the gold-supported value
   (~1.0-1.3) per the datasheet, not a generic 2.0.
3. **node_min floor vs an inner-dropped SW.** bq's SW is `inner_layer: true` (dropped to
   In2.Cu) → its *surface* pad span is 6 mm but the node is carried on the inner layer.
   → Omit node_min for inner-dropped SW nets, OR measure the node on the SW pads that
   stay on the top layer only. (lmr33630/tps61235 keep SW on top → node_min applies.)
4. **Genuinely loose decaps in the golds.** bq REGN cap 4 mm from its pin (REGN is the
   internal LDO output — a minor bypass, not a hot decoupler); tps61235 VIN cap 4.79 mm.
   → Confirm against the datasheet whether these are critical. If not, drop the rule
   (REGN) or widen its `max_dist_mm`; if yes, the gold itself is the question.

## Candidate considerations (this session's drafts — START HERE, then calibrate)

```jsonc
// bq25622 (4-layer, inner PGND plane + SW on In2.Cu; electricals vin 5.0)
[ {"rule":1,"type":"loop_min","nets":["PMID","PGND"],"cite":"§11 input hot loop"},   // budget↑
  {"rule":2,"type":"decouple","net_role":"PMID","role":"decouple","max_dist_mm":1.0,"cite":"§11 PMID"},
  {"rule":3,"type":"decouple","net_role":"VBUS","role":"decouple","max_dist_mm":1.0,"cite":"§11 VBUS"},
  {"rule":4,"type":"decouple","net_role":"BAT","role":"decouple","max_dist_mm":1.0,"cite":"§11 BAT"},
  // DROP REGN decouple (loose, minor) OR widen; SET isolation clearance ~1.0:
  {"rule":6,"type":"isolation","sensitive":"SDA","noisy":"SW","min_clearance_mm":1.3,"cite":"§11 I2C↔SW"},
  {"rule":6,"type":"isolation","sensitive":"SCL","noisy":"SW","min_clearance_mm":1.3,"cite":"§11 I2C↔SW"},
  // OMIT node_min (SW inner-dropped);
  {"rule":8,"type":"path_short","nets":["SYS","VBUS"],"cite":"§11 wide power paths"},   // 1.0 ✓
  {"rule":9,"type":"plane","net":"PGND","cite":"§11 inner GND plane"} ]                  // copper ✓
// tps25810 (load switch, 2-layer) — VALIDATES at 1.0 already:
[ {"rule":1,"type":"loop_min","nets":["IN1","GND"],"cite":"input cap loop"},
  {"rule":2,"type":"decouple","net_role":"IN1","role":"decouple","max_dist_mm":1.5,"cite":"IN bypass"},
  {"rule":3,"type":"path_short","nets":["IN1","OUT"],"cite":"wide IN/OUT"},
  {"rule":4,"type":"plane","net":"GND","cite":"GND plane"} ]   // CHECK: decouple IN1 was N/A — why?
// tps61235 (boost, 2-layer) — isolation τ↓ + check the loose VIN cap:
[ {"rule":1,"type":"loop_min","nets":["VOUT","PGND"],"cite":"boost output hot loop"},   // 0.93 ok
  {"rule":2,"type":"decouple","net_role":"VIN","role":"decouple","max_dist_mm":1.0,"cite":"VIN"}, // 0.47 — investigate
  {"rule":3,"type":"decouple","net_role":"CC","role":"decouple","max_dist_mm":1.5,"cite":"CC"},
  {"rule":4,"type":"isolation","sensitive":"FB","noisy":"SW","min_clearance_mm":1.0,"cite":"FB↔SW"},
  {"rule":5,"type":"isolation","sensitive":"CC","noisy":"SW","min_clearance_mm":1.0,"cite":"CC↔SW"},
  {"rule":6,"type":"node_min","net":"SW","cite":"small SW node"},     // 0.97 ✓
  {"rule":7,"type":"path_short","nets":["VOUT","VIN"],"cite":"wide power paths"},  // 1.0 ✓
  {"rule":8,"type":"plane","net":"PGND","cite":"GND plane"} ]
```

## Plan

1. **Read each datasheet** (bq25622 §11, tps25810, tps61235 — PDFs in each corpus dir)
   to source the REAL clearances/budgets, not guesses — same provenance discipline as
   the non-switchers (`cite` carries the §). The candidates above are a geometry-derived
   starting point, NOT datasheet-read.
2. **Calibrate against the gold** (the loop in `/tmp`-style script this session used):
   adjust budgets/drop-rules until each gold scores `placement_mean ≥ 0.95`, every
   placement rule `≥ 0.85`. If a rule can't reach it without an unprincipled budget,
   that rule **doesn't apply to that setup** — document why (the real deliverable:
   "how well do the rules apply to switchers").
3. **Wire**: add the blocks to `library/{bq25622,tps25810,tps61235_2layer}.json`; in
   `test_corpus_pipeline.py` set `GOLDS[...]["types"]` for the 3 (removes the skip,
   moves them into stages 2-3); update `test_corpus_coverage_is_explicit` (6/6 validated).
4. **Examine + report** the applicability matrix: which of the 7 types fire on each
   archetype (charger / load-switch / boost / buck / LDO / charge-pump) and which are
   N/A — the cross-archetype generality check the taxonomy needs.
5. **Re-render** `render_scoring_lenses.py` for the switchers (the datasheet-citation
   legend now covers all 6).

## Risks / open questions

- **bq's loop budget** is the hardest call — is 25 % overshoot the right target for a
  charger's PMID loop, or is the gold's 43 % acceptable (→ widen ring_fraction)? Needs
  the datasheet's switching spec, not a generic default.
- **tps25810 decouple IN1 came back N/A** (not graded) — find out why (no device GND
  pin resolved? bulk-vs-decouple binder fan?) before claiming it validates.
- The switcher golds also gate on the OLD M1-M4 + intent_ref suite — adding
  rule-compliance is ADDITIVE (a second gate), don't remove the intent tests.
- Keep it build-neutral: `layout_considerations` isn't read by `build_project`, so
  adding the blocks can't change placement (verified for the non-switchers).
