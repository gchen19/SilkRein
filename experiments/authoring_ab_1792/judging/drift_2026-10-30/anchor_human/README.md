# Anchor set 2: drift-check schematic pairs (SR-2301)

20 real schematic pairs + 2 pixel-identical controls from the first monthly drift check
(`main` 43d069a5 against `main` on 09-30 and against the round-6 base). Ids are neutral (d01..d22),
so nothing tells you which comparison or which side a pair came from. Chosen to tell judge and human
apart, not at random: 9 pairs where Opus contradicted itself between the two orders, 3 it called TIE
both ways, 4 where it preferred the older drawing, 4 where it preferred today's. `kit.json` says which
is which. **Don't open it, or the SR-2301 PR's results doc, until you've downloaded your ballot.**

## Label
1. Open `label.html` in a browser (a local file; nothing is uploaded). Click an image to open it at
   full size — the two sides often differ in one small spot. Answers autosave in that browser (under
   their own key, separate from batch 1). Expect 15–30 minutes.
2. Click **Download ballot**: `j_human.json` and `j_human.reasons.json` land in your downloads.

## Score
From `experiments/authoring_ab_1792/`:

    PY=../../kicad_mcp/.venv/bin/python
    $PY harness/anchor_drift.py ~/silkroute-eval-data/drift_anchor/kit.json ~/Downloads/j_human.json

Then commit the ballot and kit under `judging/drift_2026-10-30/anchor_human/`.
