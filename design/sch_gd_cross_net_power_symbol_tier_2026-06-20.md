# Cross-net power-symbol overlap → its own LETHAL tier + corpus floor (2026-06-20)

## Problem (from the greenfield motif-authoring handoff, NEXT #1)

A `GND` power-symbol glyph drawn on top of a `+3V3` glyph is a **visual
rail-to-rail short**: a reviewer reads the two rails as bonded, but KiCad makes
no junction node (the glyphs overlap in bbox, not at a shared anchor), so ERC is
silent (0/0). The boundary scorer *detected* it — but classified it as
`inter_net_label_overlap` at tier **SOFT**, lumped with cosmetic label grazes. So
the geometry-clean production lex was blind to it; the greenfield motifs shipped
it as an unscored residual (i2c, mcu).

This is the same defect class as the existing LETHAL "visual short" family
(`POWER_GLYPH_ON_BODY`, `WIRE_OVER_POWER_GLYPH`, `INTER_NET_WIRE_OVERLAP`) — it
was just never given its own kind.

## Change

1. **`boundary_score.py`** — new `ViolationKind.INTER_NET_POWER_SYMBOL_OVERLAP`.
   In `_classify_pair`, the `{POWER_SYMBOL}` cross-net branch now returns
   `(LETHAL, INTER_NET_POWER_SYMBOL_OVERLAP)` **when `detect_overlay_short` is
   on**; with the flag off it stays `(SOFT, INTER_NET_LABEL_OVERLAP)` exactly as
   before. Same-net power-symbol overlap is unchanged (COSMETIC
   `SAME_NET_POWER_SYMBOL_OVERLAP` — a doubled rail marker, not a short).

   Opt-in via `detect_overlay_short` is what keeps it **safe**: `_serialized_lex`
   (the selector's lethal/HARD/SOFT gate) and the legacy `build_sch` path score
   with the flag OFF, so the serialized production lex and every golden are
   **byte-identical**. Verified: promoting the cross-net case under the flag
   counts the *exact same* overlaps the off-path graded SOFT (no new geometry).

2. **`legibility.py`** — `INTER_NET_POWER_SYMBOL_OVERLAP` added to the
   area-weighted `_KIND_SEVERITY` table at the LETHAL weight (20.0), so the
   area metric also stops grading it as a 4.0 label graze.

3. **`test_sch_gd_power_symbol_overlap_floor.py`** — a ratcheted corpus floor
   (the hand-ref-relative DEBT-ledger pattern, cf.
   `test_sch_gd_corpus_lethal_floor`). Every fixture's FAITHFUL production emit
   (`driven_power_nets` artifact) must score
   `INTER_NET_POWER_SYMBOL_OVERLAP == 0`, EXCEPT named carriers:

   | carrier | debt | why |
   |---|---|---|
   | `mcu_quad_decoupling` | 4 | bridge-decap VDD glyphs graze the neighbour bridge's GND glyph — the decaps fan tighter than the gold; a placement-spread fix, not a pick |
   | `four_sided_chip` | 1 | lone GND-on-VCC stack in the dense QFN ring (flat-pack corner); needs a per-pin rail-stub-apart |

   `test_known_carriers_still_carry` makes driving a carrier to 0 a red-by-design
   ratchet (forces deleting the entry so the floor locks tighter).

4. **`test_boundary_score.py`** — 4 unit tests: default-off stays SOFT label;
   opt-in promotes to the LETHAL kind; same-net stays COSMETIC under the flag.

## Deliberately deferred

`INTER_NET_POWER_SYMBOL_OVERLAP` is **NOT** in `OVERLAY_SHORT_KINDS` (the
selector's monotone visual-short guard via `visual_short_counts`). Folding it in
would make the placer actively avoid these overlaps during selection — the
eventual fix — but the corpus still carries the debt above (the placer can't
clear it by pick alone today), and changing the `_ov` base counts risks golden
churn across the corpus. So the floor gates regressions now; fold the kind into
the guard once the debt ledger is empty (drive mcu/four_sided to 0 via the
placement-spread fix the greenfield sandbox is converging on).

Branch: `feat/cross-net-power-symbol-gate` off `main`. The greenfield
motif-authoring sandbox (`greenfield-sch-motifs`) was the motivating consumer;
this closes its NEXT #1 (the product half).
