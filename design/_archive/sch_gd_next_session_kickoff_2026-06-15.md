# sch_gd writer-improvement — next-session kickoff (2026-06-15)

**For:** a fresh agent continuing schematic-writer quality work on
`sch-gd-streamline-phase0`. This is the delta since the 2026-06-13 kickoff
(`design/sch_gd_next_session_kickoff_2026-06-13.md` — still the canonical item
list). Session memory: `project_sch_gd_item7_pullup_column_20260613.md` (read its
tail — three dated sections cover this arc).

## Where things stand (all on `sch-gd-streamline-phase0`, PUSHED, PR SR-61 OPEN)

Branch chain on top of the user's hand-wiring update:

    …3d53909 (user: "updated hand wiring")
       → 357f18f  phase0 (b) fix: pierce gate scores SAFETY on production detectors
       → 5e7f789  scorecard: promote 5 hand-polished clean refs into the gold corpus
       → a5b88db  boundary_score: net-aware exemptions (bus-tap pin + own-net glyph)

Branch is **2 commits behind origin/main** (`git log HEAD..origin/main`) — sync
before merging; a main sync can shift sch_gd geometry, so run `golden_harness` +
faithfulness FIRST after a sync. PR SR-61 is open against main (title still names the
earlier glyph-pierce metric work; update its description before merge).

**Env:** worktree `~/SilkRoute-p0` has NO own `.venv`. The shared venv
is the MAIN checkout's (`~/SilkRoute/kicad_mcp/.venv`), and its editable
install MAPPING hard-points at `~/SilkRoute/kicad_mcp/kicad_mcp` (the
MAIN tree, on phase19 — NOT this branch's code). To test p0 code you MUST temporarily
repoint that MAPPING to `…-p0/kicad_mcp/kicad_mcp`
(`.venv/lib/python3.12/site-packages/__editable___kicad_mcp_0_0_1_finder.py`, one
line) and RESTORE it when done. (A per-worktree `.venv` would remove this footgun.)
Run tests as `PYTHONHASHSEED=0 <main-venv>/bin/python -m pytest …` from the p0 dir.

## DONE this arc (committed + PUSHED, full gate train GREEN each)

1. **(b) item-① pierce gate — crystal_load_caps WIP fail RESOLVED** (`357f18f`).
   The handoff blamed a "serialize-path mismatch"; it was a DETECTOR-SET mismatch.
   `refine_glyph_pierce`'s gate scored with `detect_glyph_pierce=True`, which in
   `boundary_score` (~L945) short-circuits a wire×glyph overlap into the pierce kind
   BEFORE the `wire_over_power_glyph` overlay check — so the gate saw `wopg=0` and
   accepted a re-face the production scorecard (gp OFF) scored as overlay 1→2. FIX:
   `_counts()` takes TWO measures from one serialize — a SAFETY counter on the
   PRODUCTION detector set (gp OFF, held ≤ baseline) + a separate PIERCE objective
   (gp ON, must strictly drop). Corpus pierce 48→28, production lex unchanged.

2. **Promoted 5 hand-polished clean refs into the gold corpus** (`5e7f789`).
   `_FIXTURES` 8→13: + bus_with_third_consumer, diff_pair_mirror, dual_ic_star_ground,
   indicator_not_anchored, mosfet_gate_drive. Measured + added `_HAND_GOLD` /
   `_GD_FLOOR` / `_VISUAL_SHORT_FLOOR` / `_OVERLAY_SHORT_CEIL` (indicator=1) entries.

3. **Net-aware detector exemptions** (`a5b88db`) — spec pin→net map threaded
   `score_schematic → score_pool → detectors` (spec-less callers byte-identical):
   - `wire_through_foreign_pin`: a wire through a pin whose INTENDED (spec) net == the
     wire's inferred net is a same-net BUS TAP (KiCad bonds it), not a short. New
     helper `_pin_nets_from_spec`. A foreign pin still flags (cross_consumer green).
   - `power_glyph_on_body`: a rail glyph on a body that HAS a pin on the glyph's OWN
     net is the intended marker, not a short. New helper `_build_body_net_index`;
     `_classify_pair` gains `body_nets`.
   Downstream: **same_net_doubled_wire** became clean → PROMOTED (corpus now **14**).
   The own-net exemption corrected **four_sided**'s candidate scoring (its GND glyphs
   sit on the QFN's own GND pins) → selector picks a lower-SOFT layout (GD_FLOOR
   12→11, cosmetic 1→7 report-only, connectivity eyeballed intact); golden regen'd.
   NO other corpus fixture shifted.

## What's next — priority order

### A. Promote regulator_with_fb_and_indicator (15th fixture) — needs a 1-wire fixture nudge
Its hand ref is now ONE genuine defect away from clean. The glyph-on-body flag was a
false positive (now exempt), but it ALSO has a real `wire_over_power_glyph`: the
**PG-net wire is routed straight THROUGH the VOUT rail glyph** (interior crossing,
area 0.43mm², `enters_interior=True` — NOT net-intent, a real small overlay short).
ASK THE USER to nudge that PG wire off the VOUT glyph in KiCad (or move the VOUT
glyph), then promote exactly as #2/same_net above: measure via the scorecard path,
add `_HAND_GOLD`/`_GD_FLOOR`/`_VISUAL_SHORT_FLOOR` (+ ceilings for any sch_gd-output
residual), re-run scorecard + golden + registry.

### B. Promote i2c_bidir_ports (16th fixture) — blocked on sch_gd output
i2c's HAND ref is clean. But sch_gd's OWN output carries **2 wire_on_body** (the item
①/③ pull-up-cluster residual), which breaches the ABSOLUTE `_WIRE_BODY_FLOOR (0,0)`.
This is the same family as ① (the dominant diag defect). Fix the wire_on_body in the
pull-up/comb emit, then promote.

### C. ③ Ratchet diag detectors into production — now closer
`detect_overlay_short` was the likely-first promotion (the 2026-06-13 kickoff §③).
The net-aware exemptions REMOVED the bus-tap / own-net-glyph false positives that
were the main blockers to making `overlay_short` an absolute bar. Re-measure the
corpus's true `overlay_short` floor (now that false positives are gone) and consider
promoting it from opt-in/diag into the production lex — MEASURED, one kind at a time,
only where the corpus is genuinely clean. bq's residual overlays and four_sided's are
the gate.

### D. ⑦ i2c production LETHAL — still the only scored-lex defect (research-grade)
Unchanged from the 2026-06-13 kickoff. The pull-up scatter → SDA crossings. ⑦ was
RESOLVED for the production floor via the `pullup_column` lever (`65b157a`, earlier on
this branch); the residual is the item-①/③ diag crowding + the wire_on_body in B.

## House rules reinforced this arc (READ)

- **A scorer change cascades into the lever SELECTOR.** The selector scores candidate
  layouts via `score_schematic` WITH spec, so a detector change can shift WHICH combo
  wins → different emit → golden drift (four_sided here). When you touch a detector,
  gate the **golden_harness + registry**, not just the scorecard. Regen + EYEBALL any
  drifted golden for CONNECTIVITY (rotation-revert lesson).
- **Loosening a LETHAL detector needs adversarial verification.** Always confirm
  `cross_consumer_lethal` + `lethal_floor` stay green (real shorts still caught) — a
  net-intent exemption must require the SAME spec net, never "net unknown → exempt"
  (that re-breaks the U1.7 VCC-rail-through-foreign-pin bug).
- **Promotion gate per fixture:** hand ref must pass the 4 gold-clean tests
  (`test_hand_gold_is_clean` / `_no_overlay_short` / `_visual_short_counts_gold_zero`
  / `_no_wire_body`) AND sch_gd's own output must clear the absolute invariants
  (`test_sch_gd_invariants`: on-grid, on-page, wire_through_body=0, wire_through_own_
  body=0) + the absolute `_WIRE_BODY_FLOOR (0,0)`. Per-fixture residuals go in the
  ceiling/floor tables (overlay/visual/decap_glyph_only), NOT the absolute bars.
- Renders: `python -m kicad_mcp.authoring.sch_gd.verification.corpus_render
  <YYYYMMDD-label>` (writes PNGs + `DIAG.md` + per-fixture `.diag.json`). DIAG lex is
  a SUPERSET (all opt-in detectors); compare same-flag runs only.

## Loose ends
- PR SR-61 — sync to main, update description, run golden_harness + faithfulness post-sync.
- Review renders (this arc): `kicad_mcp/renders/streamline/corpus-20260615-exemptions-
  promotions-review/` (full corpus + DIAG.md). Earlier:
  `renders/streamline/pierce-gate-fix-20260614/`,
  `renders/streamline/hand-wiring-review-20260614/` (regulator + same_net hand refs),
  `renders/streamline/foursided-post-exempt-20260615/`.
