# Phase 10b footprint re-bench on the SR-3199 fixes (PR SR-3210)

`python -m kicad_mcp.extraction bench --check-pass --max-usd 7`, model
`claude-opus-5-5`, run 2026-12-04 05:54–06:03 UTC (579 s). Estimate $5.26;
**actual about $4.80**, with every input token, cached or not, priced at $4/MTok and output at $20/MTok.

| part | geometry | pin | pass | 12-04 run (before SR-3199) |
|---|---:|---:|---|---|
| SN74LVC245_TSSOP20 | 100 % | 100 % | PASS | PASS (100 % / 98 %) |
| SN7400_DIP14 | 100 % | 100 % | PASS | FAIL (100 % / 0 %) |
| LM358_SOIC8 | 100 % | 88 % | PASS | PASS (100 % / 88 %) |
| NE555_DIP8 | 100 % | 69 % | PASS | PASS (100 % / 62 %) |
| MMBT3904_SOT23 | 100 % | 67 % | PASS | FAIL (29 % / 0 %) |
| 2N3904_TO92 | 59 % | 100 % | FAIL | FAIL (59 % / 0 %) |

**5 / 6** (12-04: 3 / 6). No part that passed on 12-04 fails. Both 3904s now
get `analog_io` on every pin; neither has an `unclassified` pin.

The check pass changed no geometry on any scored part. The five parts with no
groundtruth (27C256, LM7805, STM32F407, STM32L412, i.MX RT1062) all extracted.

Notes:
- **MMBT3904 pin 67 %**: all three pins are `analog_io`, which is right, but the
  model gave pins 1 and 2 low confidence, and a low-confidence correct pin scores
  half. Pin names are not scored. The answer key's names were wrong, though
  (1 = E, 2 = B): the page 2 package picture against the page 12 TO-236 AB
  drawing gives 1 = B, 2 = E, 3 = C, as the model said. The key now says so.
- **2N3904 geometry 59 %** has not changed since 12-04 and is the remaining fail.
- `test_pad_frame_3184.py` read the May checkpoints as its wrong-frame inputs.
  This run replaces them, so the test and its frozen fixtures
  (`tests/fixtures/pad_frame_3184/`) are taken byte-for-byte from SR-3204, which
  makes the same change.
