# Trial: does it help an agent to know where a board is hard, and which nets are pairs? (#1054, step 3)

Written before any agent ran. Results go in the section at the end; nothing above it is changed afterwards.

**Why these two.** `causes/CAUSES.md`: with every fact on what is allowed at the object it belongs to, errors fell from
9,811 to 900, but the routers joined no more nets. So all agents now get those facts, and the trial asks for what is left:
nets that stay open, and pairs that nobody ran as pairs.

**Design.** 2 x 2. Six own boards, on each one agent for each arm: 24 agents of one model, 60 minutes, 120 CPU seconds of
routing. The arm is the only difference between the four agents of a board.

| arm | `figures.json` has |
| --- | --- |
| `plain` | what is allowed: `rules`, `planes`, `escape`, `grid` |
| `hard` | and `hard`: each signal net with a rank of how hard it will be, the map, the fullest cuts, the part pairs |
| `pairs` | and `pairs`: which nets are pairs, from which pads to which |
| `both` | and both |

**Same in every arm.** The board as numbers, with one ready distance at each object (`keep`: clearance, mask opening and
hole in one number). The brief, which says that pairs are judged and what a kept pair is. The grader, which names each pair
that is not kept on the own board. The length of the figures file. An agent without `pairs` has the names of the nets.

**Marks.** `score` = (open connections + new errors + pairs not kept) / connections. A pair is kept when both nets are
joined, half of the longer one runs beside the other, and their lengths differ by 2 mm at most. Only pairs that the person
kept too are judged. The people's own copper has 0 open and 0 pairs not kept on all 18 boards (`person.py`). A run without a
usable answer has every connection open and no pair kept.

**Boards.** `boards.json`. Own: six of the boards of `causes/` that have at least 4 judged pairs. Unseen: ten open-hardware
boards with at least 2 judged pairs, up to 950 connections and no custom rules, and the two of the held-out half of PCBench
with the most connections for each signal layer in that range (one of a family). No router ran on the unseen twelve before.

**The two questions, each with one figure named beforehand.** Every finished router runs once on each of the twelve unseen
boards, with the figures of its own arm.

1. `hard`: the share of connections left open, mean over the twelve boards.
2. `pairs`: the share of judged pairs kept, mean over the ten boards that have some.

Each set is compared within a board and at the same level of the other set: 12 pairs of agents. Exact sign-flip test on the
12 differences, two-sided, 0.025 for each question. **A set helps** when that holds and the gain is worth having: open
connections down by a quarter or more, pairs kept up by 0.10 or more. Otherwise the answer is "not shown", with the range
that the data leave open.

**Also reported, as leads only.** The own boards. The score, new errors, vias, time over all arms. Whether the two sets get
in each other's way. What each program reads of the two sets, from `RESULT.md` and from the program.

**Fixed.** 24 agents in two rounds of twelve, three whole boards in each, so that load is the same for the arms. No more
agents after the results are seen. An agent that ends without a router stays in, with everything open. A cell that opened
another router, a routed original or another cell is reported and left out together with the partner it is compared with.

**What this cannot show.** Whether another model gains the same. Whether pairs are right for the signal: impedance, the
plane under them and matched groups are not judged. Which part of `hard` did the work.

# Results (2026-12-29)

24 agents, 46 to 58 minutes each, 6.3 M tokens. 312 graded runs: 24 on the own boards, 288 on unseen ones. The report is
`design/router_bench/2026-12-28-1054-router-brief/report_trial.txt`, the rows are beside it. `trial_key.json` there says
which agent `x01` to `x24` is, `boards.json` here which boards `far01` to `far12` are.

**Neither set is shown to help.** Shares are means over the boards. Brackets: the changes that the sign-flip test does not
refuse at 0.025. They are exact here; the report reads them off a grid and prints them up to 0.002 narrower.

| question | without the set | with it | change | p | answer |
| --- | --- | --- | --- | --- | --- |
| `hard`: share of connections open | 0.080 | 0.034 | -0.046 [-0.121, +0.021] | 0.117 | not shown |
| `pairs`: share of judged pairs kept | 0.761 | 0.749 | -0.012 [-0.083, +0.046] | 0.725 | not shown |

A gain of 0.10 in pairs kept, the least called worth having, is outside the range. For `hard` large gains are still inside
it. Most programs did not use the ranking (below), so this trial cannot say what happens when a router does.

## What each router did with the sets

Six readers who did not see the results on the unseen boards read the 24 programs; `trial_programs.json`.

- **`hard`: 3 of the 12 programs that got it use it**, all for the order of the nets only. 4 load it without effect, 5
  never read it. None uses the map or the cuts.
- **`pairs`: every program finds pairs, with the set or without.** All 12 agents without the set found the pairs by name, as the brief said they could.
  All 24 programs pull the two nets of a pair together, 21 also even out their lengths.

## Where the open connections come from

**Nine of the 288 runs lost everything: 6,535 of the 11,632 open connections.** Without them `hard` changes the share by
+0.002 [-0.014, +0.015] (looked at afterwards; the plan counts such runs). Both causes have nothing to do with the sets:

- **A field we described badly, 5 runs, 4,395 open.** `far03` has a keepout drawn as a ring round the board.
  `problem.json` has the open middle of the ring in `holes`. Its guide to the fields only names that field, at the end of
  a list of what a keepout can bar, and no own board had such a keepout. 19 programs read it rightly, four do not read it,
  one tests it wrongly. Those five take the outer layers of the whole board as barred. With the ring cut into plain pieces
  they leave 97 open, and one finishes the board clean. (One now makes 193 errors, where it had drawn next to nothing.)
- **Crashes, 4 runs, 2,140 open**: `x11` on three boards, `x08` on one. Each was started twice more and crashed again: when
  a pour reaches the first cell of the grid, both programs read the cell before it.

**A wrong figure in our own file** made 845 of the 2,348 new errors. On `far09` 82 pads ask for less than the board's
minimum clearance; KiCad holds the minimum, `keep` had the pad's own value. With that corrected, all 24 routers again:
904 errors to 59, open connections 2,173 to 2,341.

Both faults were the same for every arm. The tool now explains the field and holds the minimum. With the 24 new runs on
`far09` and the five on `far03` in place of the old ones (the other 19 on `far03` were not run again), the answers stay:
`hard` -0.024 [-0.080, +0.015], p 0.334; `pairs` +0.002 [-0.083, +0.084], p 0.933. This was done after the results were
seen (`trial_corrected_rows.jsonl`).

`keep` against KiCad after the correction, on all twelve unseen boards and the 13 of the first check
(`trial_keep_check.txt`): of 2,983 test tracks a hair further off, 3 had an error, all three through the test itself; of
2,985 a hair nearer, 2,966 had one.

## Leads, not results

- **Pairs are kept when the task asks for them.** On the unseen boards 82 % of all judged pairs are kept (2,010 of 2,448,
  counted together). The pilot's routers, which nobody asked, kept 18 % on the six own boards (142 of 808, by the same
  mark, with the files of `causes/` as given). These are other boards, so the size of the gain is not measured.
- **Own boards: too easy to tell arms apart.** 21 of 24 clean in the graded run; the others 3 errors, 1 open, and 4 open
  with 6 pairs lost.
- **A clean own board says little about the next one.** On unseen boards 88 of 288 runs join everything and 39 have no
  error either. No router finishes `far08`, `far09` or `far11`.
- `hard` goes with slightly more errors (+0.005 of the connections, p 0.029; with the corrected files +0.007, p 0.017).
  One of many comparisons, and most of those programs do not use the set.
- **The rest that the plan names.** Vias for each connection: `hard` +0.060 [+0.008, +0.103], p 0.015; `pairs` -0.047
  [-0.095, +0.003], p 0.033. A run that lost everything has no vias, and without those runs `hard` has +0.037, p 0.033. CPU
  time: no difference (p 0.64 and 0.52). Score: p 0.17 and 0.82. The sets do not visibly get in each other's way: with
  both, the share open is 0.010 lower and the pairs kept 0.055 lower than the two effects add up to (p 0.72 and 0.59).
- **Other errors.** Pours cut up by tracks until a pad has too few spokes (622); mask openings drawn outside pads (`far06`,
  about 160, now named as a limit of the file); `far05`, 108 at one pad with a negative mask margin, cause not settled;
  vias beside pads whose own clearance is smaller than the distance the via's hole needs (`far07`, 72; the file now gives
  that distance as `via_hole_keep`).

## Departures from the plan

- **`pairs.json` and `base.json` of the own board lay in every agent's folder.** The first lists the judged pairs. All 24
  agents looked at it, those without `pairs` too. No program reads it, and it says nothing of the unseen boards, but it
  may make the set look less useful than it is. A next trial must keep it outside.
- **Three agents saw the command lines of other agents' processes** (`x01`, `x14`, `x17`), one of them a piece of source.
  None opened another folder. This and the point above are from the agents' session logs, which are not stored here. Without them and their partners, 9 pairs each: `hard` -0.056 [-0.164, +0.039], p 0.172;
  `pairs` -0.020 [-0.122, +0.068], p 0.652.
- A few agents had more than one process of their own router running for a while, `x13` up to four for about six minutes.
