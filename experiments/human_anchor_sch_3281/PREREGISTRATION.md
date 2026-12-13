# SR-3281 — schematic human-anchor ballot: pre-registration (2026-12-06)

> **If you are the engineer who will vote: stop here.** This file, `pairs.json` and `sealed/` say which
> drawing is which. Open the ballot page first: `~/silkroute-eval-data/sch_anchor_3281/kit/ballot/index.html`.

Written and committed before any answer exists. Nothing here is a result. No API call was made to
prepare it; every judge verdict cited is a committed ballot.

## Why

The schematic judge (`judge-schematic` skill: Opus, both orders, disagreement = TIE) gates every sch_gd
PR. Its only human anchor is one ballot (SR-2139, 2026-10-18), on round-4 pairs and partly PCB. SR-2547
extended the anchor for PCB only. The pending SR-3000 decision rests on judge counts: over rounds 2–4,
head 26 / tie 5 / base 5. Nobody has checked those counts against a human.

## The pairs (40)

`pairs.json` is the list; `select_pairs.py collect` wrote it and `select_pairs.py --check` holds the data
store to it (sha256 per image).

| class | n | rule |
|---|---|---|
| `judged` | 36 | Every scored base-vs-head pair of the SR-3000 judge runs: round 2 (11), round 3 (14), round 4 (11). Images are the exact PNGs the judge's pairs were composed from. Each round's local `report.txt` equals the committed report on `fix/3000-sch-gd-the-ufbga-81-fixture-s-single` (`source_tip` in `pairs.json`) byte for byte, or `collect` refuses. Judge verdicts at registration: r2 head 7 / TIE 2 / base 2, r3 10 / 2 / 2, r4 9 / 1 / 1. |
| `control` | 4 | Pixel-identical: one side of a sheet drawn with `random.Random("3281:schematic-anchor")` from the 36, shown on both sides. |

Presentation: `build_ballot.py` shuffles the order and tosses A/B with seed `"3281:schematic-anchor:key"`;
the result is `sealed/key.json`, committed here. The page shows each side's whole sheet at one shared
scale, with zoom/pan linked, and the judge prompt's three priorities and TIE rule verbatim
(`prompts/judge_schematic.md`). `leaks()` refuses a page or image name that says which side is which.

## What will be reported (`score_ballot.py`)

1. **Controls.** A preference on any control is reported as a false preference. Two or more invalidate
   the ballot for any judge-agreement claim.
2. **Agreement with the judge**, per round and pooled: agree / tie-move (one says TIE, the other names a
   side) / flip (opposite sides). Following the skill, a tie-move is the normal disagreement and a **flip**
   is the one to investigate. Each flip is listed with the human's one-line reason and the judge's.
3. **The human's own head / tie / base count**, per round and pooled, with a two-sided sign test on head
   vs base (ties dropped).
4. Time per pair (reported only).

## How it will be read

- The judge is **anchored on these pairs** if flips are at most 4 of 36 (the SR-2139 anchor had 1 flip
  in 13 decided pairs, scaled) and no control is preferred.
- **SR-3000's case** is supported by the human if the pooled human count is head > base with sign-test
  p < 0.05. If not, the judge's 26 / 5 / 5 is not taken as evidence on its own when SR-3000 is decided.
- Rounds 2–4 were judged under one prompt (hash in each `api_run.json`); no prompt change is made
  for this ballot.

The answers file stays out of the repo (`~/silkroute-eval-data/sch_anchor_3281/kit/answers/`). The
results write-up commits the per-pair answers and reasons, as SR-2547 did with `reasons_coded.json`.
