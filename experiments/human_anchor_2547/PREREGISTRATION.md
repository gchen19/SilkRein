# SR-2547 — second engineer ballot on PCB pairs: pre-registration (2026-11-16)

> **If you are the engineer who will vote: stop here.** This file, `pairs.json` and `sealed/` say
> which board is which. Open the ballot page first (the path is in the PR and in the kit's README).

Written and committed before any answer exists. Nothing here is a result. No judge was run and no
API call was made to prepare it; every judge verdict cited is a committed ballot.

## Why

The PCB judge's only external anchor is one engineer's ballot on 13 round-4 pairs (SR-2139): the panel
agreed on 6, moved to or from TIE on 6, took the opposite side on 1. Those pairs were mostly two
incomplete boards on the old three-panel image. This ballot asks the same engineer about pairs chosen
to be informative: both boards fab-clean, 4-layer boards with their inner layers shown, and single
planted defects whose ground truth is known.

## The pairs (22)

`pairs.json` is the list; `select_pairs.py` is the rule as code and `select_pairs.py --check` (and the
test) hold the file to it. Boards are the committed arm outputs under
`experiments/authoring_ab_1792/runs*/` and the planted variants of
`experiments/judge_planted_defects_2542/manifest.json`. Nothing was routed.

"Fab-clean" is the committed `eval_summary.json` of the arm: 0 DRC errors, 0 unconnected items, an
exact netlist. "Judged" means a committed round-gate ballot under the production panel-stack
stimulus (`judging/stimulus_2541`, or the planted set's `judging/stack_v1`).

| class | n | rule | pairs (panel verdict at registration) |
|---|---|---|---|
| `fabclean_2L` | 6 | Of the 14 judged 2-layer pairs with both boards fab-clean (afe4ch 8, rp2040_min 6): per circuit, a draw seeded `"2547:<circuit>"` of one pair the panel decided, one it tied, and one from the rest. | afe4ch: A_opus vs A_sonnet (A_opus), E6_fable vs E7_fable (TIE), A_opus vs E7_opus (A). rp2040_min: A_fable vs E7_fable (A), A_fable vs A_sonnet (TIE), A_fable vs A_opus (TIE) |
| `fabclean_4L` | 2 | Every judged daq_node pair with both boards fab-clean, plus every pair of two fab-clean daq_node boards other than the A build that was never judged. | A vs E7_opus (E7); E5_fable vs E7_opus (**no judge ballot**) |
| `nearclean_4L` | 4 | Every other judged daq_node pair where both boards have 0 DRC errors, an exact netlist and at most 4 unconnected items, without the A build. | E5_fable vs E6_fable (TIE), E6_fable vs E7_fable (E6), E6_opus vs E7_opus (TIE), E7_fable vs E7_opus (E7_opus) |
| `planted_seen` | 4 | Planted pairs the panel preferred the unchanged board on under the panel stack, one per defect class. | rp2040_min: B.Cu ground pour removed (6 of 6 ballots prefer the unchanged board), decap moved to 10 mm (5). daq_node: slot in the In1 plane under USB (6), 45 mm of signal track on the In1 plane (6) |
| `planted_missed` | 4 | Planted pairs the panel tied on under the panel stack, one per defect class and magnitude. | rp2040_min: 67 mm net left open (4 of 6 ballots prefer the unchanged board; Sonnet and Fable each split by order). daq_node: 3.3 mm net left open (0), decap moved to 20 mm (0), 12 pointless vias (4) |
| `control` | 2 | The two planted base boards against themselves, pixel-identical. | rp2040_min (2-layer), daq_node (4-layer) |

4-layer pairs: 12 of 22 (6 arm pairs, 5 planted, 1 control), every one with In1.Cu and In2.Cu shown.
Planted pairs by prompt priority: two priority 1 (open nets), five priority 2, one priority 3.

### What could not be supplied

- **Six fab-clean 4-layer pairs do not exist.** Three daq_node boards in the repo are fab-clean
  (the A build, round 5's Fable build, round 7's Opus build), and the A build's inner layers are
  empty. That gives two informative fab-clean pairs, one of which has never been judged. The other
  four 4-layer arm pairs are `nearclean_4L`: 0 DRC errors, 1–4 unconnected items on one or both
  boards (`pairs.json` carries each side's counts). They are reported as their own class and are not
  counted as fab-clean anywhere.
- **Nothing denser than daq_node** (QFN-56, 4 layers, 90 × 70 mm). The issue's "at what board
  density" can be answered only up to that.
- **One pair has no judge verdict** (`daq_node__E5_fable~E7_opus`). It is in the ballot because it is
  one of the two fab-clean 4-layer pairs there are; the scorer lists it and leaves it out of every
  agreement count until ballots for it exist (one round-gate pair, about $0.17).
- Planted pairs come from the 13 already judged on the panel stack, so afe4ch has no planted pair
  and three classes the old image saw (connector off the edge, power narrowed, orthogonal jogs) are
  absent. The full planted re-judge (SR-2559) can replace `stack_v1` as the judge column without
  touching this ballot: `score_ballot.py --planted-ballots <dir>`.

## Presentation

- Order and sides come from `random.Random(2547)` over `pairs.json` (`build_ballot.make_key`):
  the pair order is shuffled; an arm pair's left side is a coin; the eight planted pairs are
  **balanced**, the unchanged board on the left of exactly four (which four is seeded), so answering
  one side throughout scores 4 of 8. The result is `sealed/key.json`, committed with this file.
- The page shows each board as the views the judge's stack is made of — `harness/pcb_stimulus.py`'s
  FRONT VIEW and one panel per copper layer, same renders, same labels — as separate views at the
  400 dpi the stack is composed from, both boards at one scale, with pan and zoom. The 15 arm
  renders are pixel-identical to the stacks the judges were sent on 2026-11-09. The judge receives the whole pair reduced to
  the vision limit (0.89 of that for an rp2040_min pair, 0.42 for a daq_node pair in `stack_v1`).
  The engineer therefore sees the same drawing at a higher resolution, and can zoom; that is the
  point of the comparison and also its limit: a disagreement can be resolution rather than judgment.
- The page shows the three priorities and the TIE rule of `prompts/judge_pcb.md` verbatim.
- The page, the image names and the image metadata carry no model, arm, round, variant or path
  (`build_ballot.leaks` refuses the page otherwise). Pairs are `p01`…`p22`, sides `A` / `B`.
- Answers: A / B / Tie, an optional one-line reason, seconds on the pair. One pass, one orientation.

### Known limits of the design

- **The same board recurs.** The daq_node planted base is a side of 8 pairs and the rp2040_min base
  of 5. A judge sees each pair cold; the engineer will recognise a board by the third time. Later
  planted pairs are therefore easier for the engineer than for the judge. The order is seeded and
  recorded, so the scorer's per-pair table shows whether detection rises with position.
- **Equal image sizes mark a pair as "same board twice"** (planted or control) for the engineer and
  the judge alike.
- One engineer, one pass, 22 pairs. Six pairs per class at most: a class row is a count, and its
  exact interval is printed so that nobody reads it as a rate.

## Analysis, fixed now

`score_ballot.py` prints all of it; nothing else will be reported as a headline.

1. **Agreement, human vs panel** (round-gate panel, both orders) as agree / tie-move / flip, per
   class, for all fab-clean arm pairs, all arm pairs, all planted pairs and all 20 non-control pairs
   (19 until the unjudged pair is bought), each with the exact (Clopper–Pearson) 95 % interval on
   "agree". The same three numbers per judge (Opus, Sonnet, Fable, each in both orders).
2. **The first anchor beside it** (13 PCB pairs, panel 6 / 6 / 1) and **pooled**. The pooled row adds
   two instruments (old image and prompt vs the panel stack) and is a count, not a rate.
3. **Detection on planted pairs**: the engineer prefers the unchanged board / ties / prefers the
   planted board, with the exact interval, split by whether the panel saw it, beside the panel on
   the same pairs. Each reason is then read against what was planted (as SR-2542 did): preferring the
   unchanged board for another reason is not detection.
4. **Identical pairs**: a preference on either is the engineer's false-preference floor (the panel:
   0 of 24 on the stack).
5. Reasons are coded into criteria after the ballot (issue step 2); that coding is not blind and is
   reported as such.

Reading rules, from the first anchor: a judge naming a side where the engineer says TIE is the
normal disagreement; a judge on the opposite side is the one to investigate. The issue's acceptance
question — is the panel usable as a PCB quality oracle on fab-clean pairs — is answered from the
"all fab-clean arm pairs" row (8 pairs, 7 judged) and the flips in it, not from the pooled count.

## Files

| | |
|---|---|
| `select_pairs.py`, `pairs.json` | the rule and the list |
| `sealed/key.json` | which ballot pair is which, and which side is A |
| `build_ballot.py`, `ballot_template.html` | the kit: renders, images, one local page |
| `score_ballot.py`, `anchor_lib.py` | the scorer |
| `kicad_mcp/tests/test_human_anchor_2547.py` | list = rule, key = seed, page names nothing, scorer on synthetic answers |

The kit (page + images) is not committed: `build_ballot.py kit` rebuilds it under
`~/silkroute-eval-data/pcb_anchor2_2547/`.
