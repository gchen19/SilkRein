# SR-3432 — schematic human-anchor ballot 2: pre-registration (2026-12-09)

> **If you are the engineer who will vote: stop here.** This file, `pairs.json` and `sealed/` say which
> drawing is which. Open the ballot page first: `~/silkroute-eval-data/sch_anchor2_3432/kit/ballot/index.html`.

Written and committed before any answer exists. Nothing here is a result. No API call was made to
prepare it; every judge verdict cited is a committed ballot.

## Why

Ballot 1 (SR-3281) was decided by one convention: every one of the human's 36 reasons named the crystal
connection. It could not test the judge's priorities 1–2 (misleading connectivity, illegible text).
This ballot uses pairs whose only change is **text legibility**. No part moves and no motif changes, so a
human preference here has to come from reading the text.

## The pairs (40)

| set | source | judged pairs | in ballot | judge verdict of the drawn pairs |
|---|---|---|---|---|
| `p2387` | SR-2387 / PR SR-2403, `judging/pr_2387/main`: a rail's net name moves off a neighbour's text | 11 | all 11 | head 6 / TIE 5 / base 0 |
| `p2310` | SR-2310 / PR SR-2350, `judging/pr_2310/main`: a power symbol's net name drawn clear of its own arrowhead | 63 | 25, per verdict in proportion (seeded `"3432:schematic-anchor-2"`) | head 20 / TIE 5 / base 0 |
| `control` | one side of a seeded draw from the 36, shown on both sides | | 4 | TIE |

**The images are rebuilt, not copied.** The judged PNGs were never committed.
- `select_pairs.py render` takes each judged fixture's golden at the judge-record commit (head) and its parent (base); the commits are in `pairs.json` `sources`.
- It renders both with the judge harness, `render_sheets.py`.
- `collect` recomposes every one of the 74 judged pairs with `compose.pair_image` and **refuses unless the size equals the `px_disk` in the committed `api_run.json`**. All 74 match.

The page, key and leak check are ballot 1's (`build_ballot.py`). The key is seeded `"3432:schematic-anchor-2:key"` and committed here.

## What will be reported (`score_ballot.py`)

The same four items as ballot 1:
1. control false preferences;
2. agree / tie-move / flip with the judge, per set and pooled;
3. the human's head / tie / base count, with a two-sided sign test on head vs base;
4. time (reported only).

Each flip is listed with both reasons. The judge never chose base on these pairs, so a flip here means
the human chose base where the judge chose head.

## How it will be read

- **Ballot valid** if at most 1 control is preferred.
- **Judge anchored on priority-2 (text) differences** if flips are at most 4 of 36 and no control is
  preferred (the same bar as ballot 1).
- **Expected:** many human TIEs, because the changes are small; the judge itself said "nearly
  identical except…" on several. Per the judge-schematic skill, a judge LEFT/RIGHT where the human says
  TIE is the normal disagreement and does not count against anchoring. A tie-move rate above 50 % is
  reported as "the judge sees differences a human does not weigh", not as a failure.
- **Reasons:** if more than half name a single convention again, the result is reported as
  convention-dominated, as in ballot 1.

The answers file stays out of the repo (`~/silkroute-eval-data/sch_anchor2_3432/`).
