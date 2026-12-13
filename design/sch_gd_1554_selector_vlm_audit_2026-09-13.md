# sch_gd SR-1554 — pairwise VLM audit of selector picks: first pass (2026-09-13)

Loop 2 of epic SR-1555. Tool: `kicad_mcp/scripts/audit_selector_vlm.py`. Tests:
`tests/test_audit_selector_vlm_1554.py` (13, hermetic, ~2 s). Lane:
`.github/workflows/vlm-audit.yml` (dispatch only).

## Method

- **Arms.** For each fixture with a recorded combo: `pick` = `golden.emit_fixed(fx, combo)`,
  `empty` = `golden.emit_fixed(fx, {})`. Both are ONE explicit `_run_once` —
  `run_on_spec` with empty kwargs would run the auto-select sweep instead (SR-126's method
  note). `hand` = `tests/datasets/hand_authored_references/<fx>/good_placement.kicad_sch`
  when it exists.
- **Images.** `render_schematic(crop=True)` at 150 dpi for every panel, so a pair shares a
  scale, then padded side by side and captioned LEFT/RIGHT. Left/right is a coin flip drawn
  from the row key: independent of which arm is the pick, identical on every re-run, and
  recorded in the row.
- **Blindness.** `judge --export` writes only `{key, image}` plus a rubric that never
  mentions a selector, a pick or a score.
- **Judge.** This box has no API key, so one blind general-purpose agent judged the batch
  (14 images, ~80 s).
- **Ruler.** Each arm's `(lethal, hard, soft, cosmetic)` under the `production` and
  `eyeball` lenses. A blind spot is a comparison where the judge prefers the arm the ruler
  ranks strictly lower (`inverted`), or prefers one arm where the ruler ties (`unseen`).
  Only judgments at confidence >= medium count.

## Result — the 11 fixtures SR-126's guard measured (`--guard11`, ~4 min)

| fixture | comparison | pick lex | other lex | ruler prefers | judge prefers | judge's reason |
|---|---|---|---|---|---|---|
| back_to_back_fet | pick_vs_empty | (0,0,0,7) | (0,0,0,5) | empty | pick (low) | left names VIN and VOUT nets; otherwise same |
| bjt_current_mirror | pick_vs_empty | (0,0,0,3) | (0,0,0,2) | empty | empty (medium) | part value over Qref body and +5V glyph on PWR_FLAG |
| current_source | pick_vs_empty | (0,0,0,3) | (0,0,0,1) | empty | tie (low) | near identical; adds COLL/SENSE labels |
| current_source | pick_vs_hand | (0,0,0,3) | (0,0,0,4) | pick | pick (medium) | Rb2 10k value crowds PWR_FLAG |
| dual_ic_star_ground | pick_vs_empty | (0,0,0,0) | (0,0,0,4) | pick | tie (low) | both legible, minor GND/flag wiring |
| led_bank4 | pick_vs_empty | (0,0,6,10) | (0,0,6,8) | empty | empty (low) | S0-S3 labels into crowded resistor/LED text |
| **max38641** | pick_vs_empty | (0,0,0,11) | (0,0,0,6) | empty | **pick (medium)** | C2/C3 over U1 area and wires looping outside the frame |
| mcu_dec_bank | pick_vs_empty | (0,0,8,6) | (0,0,8,5) | empty | pick (low) | DEC labels tie caps to pins |
| mcu_decoupling_congestion | pick_vs_empty | (0,0,12,18) | (0,0,12,17) | empty | tie (low) | stacked IO labels vs long wires |
| mosfet_high_side_switch | pick_vs_empty | (0,0,0,5) | (0,0,0,2) | empty | empty (low) | DRAIN label crowds AO3401A |
| mosfet_high_side_switch | pick_vs_hand | (0,0,0,5) | (0,0,0,3) | hand | hand (medium) | Rpu name over body, AO3401A over DRAIN |
| same_net_doubled_wire | pick_vs_empty | (0,0,1,4) | (0,0,2,2) | pick | tie (low) | both route R1-Y outside the frame |
| tps59124 | pick_vs_empty | (0,1,3,53) | (0,1,3,52) | empty | tie (low) | near identical |
| tps59124 | pick_vs_hand | (0,1,3,53) | (44,10,16,94) | pick | pick (high) | hand has wires through resistor bodies, overlapping text |

| comparison | rows | pick | tie | other | pick wins | pick wins or ties |
|---|---|---|---|---|---|---|
| pick_vs_empty | 11 | 3 | 5 | 3 | 0.27 | 0.73 |
| pick_vs_hand | 3 | 2 | 0 | 1 | 0.67 | 0.67 |

## What it says

1. **These 11 were chosen because the ruler rates `{}` better, and the judge mostly does
   not.** On 10 of the 11 pairs the only difference is the cosmetic tier, or a soft-for-
   cosmetic trade. The judge called 5 of those ties and 3 in favour of the pick. Only
   `bjt_current_mirror` got a judgment of `{}` at medium confidence. So a strict-lex
   fallback to `{}` would buy little the eye can see. That supports SR-126's decision to fall
   back on the HARD tier only.
2. **One blind spot, filed as SR-1605.** In `max38641`'s `{}` emit, two nets leave the
   subsystem frame and loop back, and C2 sits against U1's pin column. Everything there is
   priced cosmetic, so the ruler rates it cleaner (6 vs 11). Recorded in
   `tests/goldens/audit_selector_vlm/exceptions.json`.
3. **The `tps59124` hand reference scores (44,10,16,94)**, and the judge also calls it
   worse than the pick at high confidence. That `good_placement.kicad_sch` is not a usable
   reference as it stands. Pick-vs-hand rates for it measure the reference, not the selector.

⚠ One judge, one pass, and 9 of 14 judgments at low confidence. The inter-judge ceiling
from SR-1553 is 0.86, so treat single low-confidence rows as noise. Before a blind spot drives
a scorer rule, get a second judge (re-export and re-judge with a different agent or model).

## Re-run

```bash
cd kicad_mcp
python scripts/audit_selector_vlm.py sheet --guard11 --out <dir> [--prev <old>/audit.jsonl]
python scripts/audit_selector_vlm.py judge <dir>/audit.jsonl --export      # blind batches
python scripts/audit_selector_vlm.py judge <dir>/audit.jsonl --ingest <dir>/batches/answers_*.jsonl
python scripts/audit_selector_vlm.py report <dir>/audit.jsonl --lens production,eyeball \
    --assert-no-blind-spots --exceptions tests/goldens/audit_selector_vlm/exceptions.json
```
