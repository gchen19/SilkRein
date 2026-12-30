# Why do routers written by agents fail on boards they have not seen? (#1054, step 1)

Written before any router ran on these boards. Results go in the section at the end; nothing above it is changed
afterwards.

**Question.** The pilot could not say which information helps, but the reasons for its errors could: a rule that was in
the files and not used, and one number in the wrong form. This run looks for such causes on more and harder boards. No
agent writes anything here.

**Routers.** The eight of the pilot, unchanged (`w1` to `w8`), 120 CPU seconds a run, one run each.

**Boards.** 24, in `chosen.json`: 12 from the development half of PCBench, 12 open-hardware boards from `outside.json`,
two of them originals of KRT's test boards. Chosen by `facts.py` for these reasons: at least 100 connections, KiCad
leaves fewer than 499 open on the bare board (it stops counting there), and a rule the pilot's own boards did not need,
or recorded routers that fail, or many pours on signal layers. The held-out half was not looked at. It stays unseen for a
later test with new agents.

**Files.** `given`: today's figures in the form the pilot had them. The mask margin is one number in `rules`, a via has the
size of its class, a bare hole is a pad without a net.

**What is counted.** Open connections and new errors by KiCad, by kind, as in the pilot; `strict_new` counts errors along
the whole track. For nets that are pairs by name: the share of their track that runs side by side, for the router and for
the person. No rule asks for it, so it is no part of the score.

**A cause is confirmed when** only that fact is changed in the files, the same routers run again on the boards where the
kind of failure occurred, and its count falls by at least half over all runs without a rise of open connections that is as
large. Otherwise it is reported as not confirmed. The changes planned beforehand, all in `run.py`:

| form | the only change |
| --- | --- |
| `mask` | each pad's clearance is at least its own mask margin, and the one number is gone |
| `ring` | a net's via is as wide as the board's minimum ring makes it |
| `hole` | pads with a hole, bare holes and vias ask for what the wall of the hole asks for |
| `all` | the three together, on all boards |
| more time | four times the CPU time, on the boards with open connections |

Causes found while reading the failures get a change of their own and are marked as found afterwards.

**What this cannot show.** Whether an agent would have used the fact, or written a better router with it. And all eight
routers come from one model.

# Results (2026-12-29)

596 runs. Tables: `report_causes.txt`, `causes_rows.jsonl` and `causes_pairs.jsonl` in
`design/router_bench/2026-12-28-1054-router-brief/`.

**First runs** (192, files as given): 24 clean, 64 with 0 open; 5,890 open connections and 9,811 new errors.

## One fact changed

The same routers on the boards where they had that failure. Errors are those of that fact; "open" is all open
connections of these runs.

| form | fact | runs | errors | open | verdict |
| --- | --- | --- | --- | --- | --- |
| `mask` | mask margin at each pad | 76 | 3,903 to 45 | 1,729 to 978 | confirmed |
| `hole` | distance to the wall of a hole | 25 | 3,387 to 87 | 665 to 731 | confirmed |
| `ring` | via as wide as the board's least ring | 6 | 588 to 0 | 26 to 28 | confirmed |
| `exact` * | minima rounded up, not to the nearest | 3 | 443 to 0 | 1 to 1 | confirmed |
| `custom` * | one board's custom rules as numbers | 5 | 339 to 41 | 37 to 20 | confirmed |
| `drawn` * | logos and text in copper | 15 | 247 to 0 | 172 to 135 | confirmed |
| `edge` * | distance to the edge and to slots | 8 | 94 to 24 | 128 to 132 | confirmed |
| `floor` * | a least track width of 0 | 7 | - | 1,321 to 499 | confirmed |
| `fill` * | how each pour fills | 11 | 53 to 47 | 72 to 60 | **not confirmed** |

\* found while reading the failures, not planned.

- **All of them together** (`every`, 192 runs): new errors 9,811 to 900, clean runs 24 to 39, boards that at least one
  router finishes clean 8 to 14. Open connections 5,890 to 4,478, but fewer in 45 runs and more in 59. Runs with 0 open:
  64 to 63. **Facts on what is allowed remove errors. They do not make a router join more**, with two exceptions:
  - a width of 0 made KiCad refuse the whole board, or the router lay nothing;
  - `w3` and `w8`, the only ones that read the one widest margin, kept it from every pad. In `mask` their open
    connections fell from 1,262 to 492 in 24 runs; those of the others went from 467 to 486.
- **Errors left with every fact right:** pair length rules of one board (293; no form changes them), clearance (268: necks
  and vias near fine pads, and rounding, in the routers' own code), pour spokes (180), mask (61), the rest under 50.

## Connections still open

With every fact right, 2,733 of the 4,478 are from 9 runs that crashed or were killed at the time limit; five of them are
`w2`, which writes nothing until it ends. Of the rest 1,274 are on signal nets and 471 on poured nets.

- **More time is not confirmed as the cause.** Four times the CPU time on 16 runs: 642 to 566 open, and 61 of those 76
  in one run. Nine of the 16 did not change at all.
- **The boards are not too full.** By the figures no cut on any of the 24 boards is over its room.
- **It is seldom the net.** 526 signal nets are open in at least one run that ended, 12 in all such runs of their board.
  What one of these routers leaves, another one joins.
- **Which nets it is, the brief can partly say** (`where_open.py`, 18 boards, found afterwards). The chance that a net
  left open has the higher value than one that no router left: crossings 0.73 [0.68, 0.78], tree length 0.70 [0.64,
  0.75], the fullest map cell on the way 0.68 [0.62, 0.73], a pad with a hard exit 0.54 [0.51, 0.61]. 0.5 is chance.

## Pairs

143 pairs by name, drawn by people on 19 boards. The share of a pair that runs side by side is 0.89 for the person and
0.16 for the routers (medians, same pairs); the two tracks differ by 0.01 mm and 0.83 mm. `pairs` was in the files. **None
of the eight programs reads it**, and nothing in the score asked for it.

## How sure this is

- **Chance.** 32 first runs were made again with nothing changed. Errors: 2,054 and 1,951. The halvings in the table are
  far outside that.
- **Open connections are less certain.** In the same 32 runs they went from 508 to 1,150: more in 16 runs, fewer in 2,
  and 449 of the 642 from one run that was killed. The machine was busy: a CPU second took 2.7 s by the clock, against
  1.04 in the first runs, so these runs had less done in the same limit. That is not chance alone, and this test cannot
  separate the two. `every` (1.31) has some of it, so its open connections may read too high.
- **Four times the CPU time** was less than four times the work, for the same reason (2.27 against 1.42).
- One model wrote all eight routers.

## Departures from the plan

- `c02` was dropped: its net class asks for a track wider than the pads. `c25` took its place. Its rows are in the file
  and in no table.
- `all` (three forms) was not run. `every`, which holds it, was.
- More time was to run on all boards with open connections, with the files as given. It ran on 16 of 125 runs drawn by
  lot, in the form `every`.
- The runs for a changed fact are those with at least 3 errors of it, so a small part of each fall is the return to the
  usual. The repeats had the same choice.
- `fill` ran for `w1` and `w6` only.
- **A mistake in `run.py`.** The first `mask` and `every` gave pads without a net a clearance below their class. The
  routers used it, and clearance errors rose from 344 to 607. The tool never had this fault. 140 runs were made again;
  the tables hold the new ones.
- KiCad refills the pours of each result and then names other places for faults that the bare board has too. For pour
  spokes and overlapping pours `compare.py` therefore counts only the surplus over the bare board.
