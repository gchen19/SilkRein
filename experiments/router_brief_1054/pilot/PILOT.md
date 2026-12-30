# Pilot: does an agent write a better router when it is given these figures? (#1054)

Written before any agent ran. Results go in the section at the end; nothing above it is changed afterwards.

**Design.** 2 x 2: with or without the *legal* sets (`rules`, `planes`, `escape`, `grid`: what is allowed), with or without the *strategic* sets (`nets`, `congestion`, `order`: where the trouble will be). Two boards, one agent per arm and board, eight agents of one model, started together.

**Same in every arm.** The board as numbers (`problem.json`, without layer and net roles), the brief with its list of things to measure and of methods, KiCad's verdict with positions, 60 minutes of wall time, 120 CPU seconds of routing. The figures file has the same length in every arm: the shorter ones are filled up with a list of parts.

**Boards.** From the four-layer benchmark of #658, which records what Freerouting, KRT and Trouting do on them. Own boards: `alpha` = eeg_brainboardv1, `beta` = draco_draco: on both, one of the three gets a clean board and two do not. Six others are for the finished routers only (`FAR` in `kit.py`). All eight are in the held-out half of the backtest, so no threshold was set on them. Names and title blocks are removed.

**Outcomes.**
1. Primary: `score` = (open + new errors) / connections of the final router on its own board, run again by us with 120 CPU seconds, median of three runs.
2. The same on the six other boards, mean per router.
3. From `history.jsonl`: minutes to the first clean board, and the best score by minute 30.
4. From `RESULT.md` and the program: which sets were used, and for what. A set nobody used gets no credit.

**Contrasts.** Legal = mean of (legal, both) less mean of (base, strategic); strategic likewise. Legal on the primary outcome is the one named beforehand; the rest is exploratory.

**What this can and cannot show.** With two boards no test can reach significance, whatever the figures do (six boards that all agree give p = 0.031). This is a pilot: it shows whether the kit works, whether there is room between the arms, which sets agents open and use, and how large a real run must be. It cannot rank single sets, and no difference seen here is a proof.

**Invalid run.** A cell that opened a file outside its rules (another router, the routed original, another cell) is reported and left out.

# Results (2026-12-28)

Eight agents, one model, 53 minutes, 1.94 million tokens. Tables: `report_pilot.txt` and `pilot_rows.jsonl` in
`design/router_bench/2026-12-28-1054-router-brief/`.

**Outcome 1, own board: no difference, because the boards were too easy.** All eight routers have 0 open. New errors
are 0 in 22 of 24 runs, and 1 in two runs of beta-base. The named contrast (legal, median of three runs) is 0.0000 on
alpha and -0.0012 on beta. Freerouting, KRT and Trouting each leave one of these boards unclean, so this says that the
kit and the brief work; it says nothing for or against the figures.

**Outcome 3, time: no difference either.** First clean board after 7 to 15 minutes (base 11, 14; legal 12, 8;
strategic 14, 7; both 9, 15). All had a clean one by minute 30.

**Outcome 2, six unseen boards (exploratory).** Open connections / new errors:

| arm | far1 | far2 | far3 | far4 | far5 | far6 | mean score |
|---|---|---|---|---|---|---|---|
| alpha base | 0/5 | 0/67 | 0/191 | 0/19 | 0/3 | 0/226 | 0.52 |
| alpha legal | 0/7 | 0/76 | 7/170 | 1/21 | 0/4 | 0/159 | 0.42 |
| alpha strategic | 0/7 | 0/82 | 0/199 | 0/20 | 0/4 | 1/235 | 0.56 |
| alpha both | **92**/0 | 0/152 | 1/0 | **62**/0 | 0/4 | 0/152 | 0.47 |
| beta base | 0/13 | 0/0 | 2/168 | 0/23 | 0/6 | 0/265 | 0.52 |
| beta legal | 0/6 | 0/61 | 0/158 | 0/13 | 0/1 | 0/165 | 0.40 |
| beta strategic | 0/9 | 0/78 | 1/170 | 0/30 | 0/2 | 4/486 | 0.93 |
| beta both | **90**/0 | 0/0 | 0/0 | **61**/0 | 0/4 | 1/0 | 0.11 |
| *the person's own tracks* | 0/11 | 0/188 | 0/103 | 0/75 | 0/0 | 0/29 | |

Contrasts: legal -0.09 (alpha) and -0.47 (beta), strategic +0.04 and +0.06; minus is better. One agent per cell, and
the six boards are not six repeats of an agent. KiCad stops counting an error kind at 199, which one run
reaches (beta strategic, far6).

**Nearly all of these errors are three rules that no own board needed**: a mask opening wider than the clearance
(2,034 errors), a via whose ring is below the board's minimum although its class says so (793), and the distance from
a hole (594). Each was in the files of every arm except the mask margin, which only `rules` had.

- **The two `both` routers read the mask margin and have no mask error on any board; the six others have 309 to 399
  each.** The two `legal` agents had the same figure and did not use it, because their own board did not need it.
- **The same figure left 61 to 92 connections open on far1 and far4.** `rules` gave one number, the widest margin:
  0.508 mm, which belongs to a few alignment marks. The other pads need 0.1 to 0.2 mm. Both routers kept 0.508 mm from
  every pad.
- **We checked that cause after the runs.** Same routers, same boards, only that number set to 0.2: open 90, 92, 61 and
  62 became 0, 0, 0 and 0, with 0, 0, 5 and 2 new errors (`pilot_mask_check.txt`).

The margin is now with each pad in the problem file, `rules` gives counts instead of the widest, and the via size is
raised to the minimum ring. No router was written with the corrected files.

**Outcome 4, what the agents used.**

| set | used for |
|---|---|
| `planes` | by all four that had it: which layers take signals, a model of the pours |
| `escape` | read by two, to leave out an escape stage; by two programs, for the grid step |
| `rules` | mask margin by two; classes by none, since the problem file has them per net |
| `grid` | the offset by one |
| `congestion` | the fullest cuts and the fill, by all four that had it, to choose plain rip-up and re-route without a planning stage; `fit_by_layer` by one program, to guess the plane layers its arm was not told |
| `order` | the price of a via, by one |
| `nets`, the map, the part pairs | by nobody |

All eight wrote their own model of how a pour fills (least width, thermal gap, spokes, islands). The figures for it were
not in the problem file; one agent read them from the board. They are in it now.

**Deviations and faults.**
- No agent opened a file outside its rules. Six saw parts of other agents' command lines in lists of processes, one of
  them sampled another's process by mistake and saw one function name. No cell is left out; a next run needs separate
  machines or users.
- The figures came from code that was corrected afterwards. On alpha the outline lacked a notch in all arms, about 2 mm,
  and the strategic figures had one false cut because of it.
- The column `strict new` was first published wrong: that count ran without the board's project, so KiCad held it to its
  own default of 0.2 mm (493 where 0 is right). It is corrected in the rows and the table. The score never used it.
- The final grading ran on a loaded machine. The limit is CPU time (120 s) and no run went over it.

**For a real run.** Own boards that need the rules the unseen ones have (mask margin, ring, hole distance, keepouts,
arcs), and harder ones: with these two, the primary outcome cannot tell arms apart however many agents run. The
spread between agents on unseen boards is about as large as any contrast here, so a size cannot be worked out from
this pilot.
