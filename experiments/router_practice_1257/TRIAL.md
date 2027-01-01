# Trial: do practice boards, or exact distances on each object, help an agent write a router? (#1257)

Written before any agent ran. Results go in a section at the end; nothing above it is changed afterwards.

**Why these two.** In #1054's trial 31 of 288 runs on unseen boards were clean, though 21 of 24 routers were clean on
their own board. Some of the worst losses were crashes, or features that the agent's own board did not have. And exact
distances on each object cut the errors of finished routers from 9,811 to 900, but no agent had written a router from them
in a fair comparison.

**Design.** 2 x 2. Six main boards, on each one agent for each arm: 24 agents of one model, 60 minutes, 120 CPU seconds of
routing.

| | rules where KiCad keeps them (`spread`) | exact distance on each object (`ready`) |
| --- | --- | --- |
| the main board only (`one`) | 6 agents | 6 agents |
| the main board and three more (`four`) | 6 agents | 6 agents |

- **`four` has no more time.** 60 minutes for all boards together: the question is how to spend an hour.
- **`spread` lacks nothing.** It has the net classes, mask margin, minima, and what a pad sets for itself, each once and
  with the text that says how they combine. `spread.py` works out every distance again from that form alone; on every
  board of the trial they equal those of `ready`. `ready` is the file that `export_router_brief` writes.

**Same in every arm.** The task, the marks, the grader with KiCad's report on the agent's own boards, the figures about each
board. The agents know that only the unseen boards count, how many connections and layers those have, and that they may have
things that their own boards do not.

**Boards.** Chosen by rule, `pick.py`; `boards.json` is what it wrote. Main: of #1054's harder boards the six that the
pilot's routers left most open, without the main boards of the last trial and boards with custom rules. Practice: one after the
other the board that shows most features not seen yet, from a list of 20 kinds of thing a router has to handle. The unseen
twelve are those of #1054. They had no part in the choice of boards. But who wrote this plan knows how routers failed on
them, and wrote the list of features with that knowledge.

**Rules that a project only warns about.** On three boards that agents get (`c16`, `c17`, `c25`) the project lists a
distance of the file as a warning, or ignores it: the grader would teach that the file asks too much. On the boards that agents get,
clearance, hole, edge and mask distances now count as errors. The unseen boards are as in #1054.

**The named figure**, for both questions. Every finished router runs once on each unseen board, with the form it was
written for. Fault share of a run = (open connections + new errors + pairs not kept) / connections, at most 1. A router's
figure is the mean over the twelve boards of log(0.002 + fault share), so that one lost board does not outweigh the other
eleven.

**Test.** Each question compares agents of the same main board at the same level of the other question: 12 differences, exact
two-sided sign-flip test. Both together are held to 0.05 by Holm's rule: the smaller p must be 0.025 or less, the other then 0.05.
**It helps** when that holds and faults fall by a fifth or more. Otherwise the answer is "not shown", with the range that the
data leave open. From the spread in the last trial, a fall of about a third or more would probably be seen; a smaller one
may be missed.

**Also reported, as leads only.** Open connections, errors, pairs kept, boards joined, boards lost (60 % or more open),
the faults without pairs, crashes, whether the two get in each other's way, what the programs do with the features that only
the practice boards had.

**Machine.** A round starts when a process gets a CPU second in 1.3 s of wall time or less, three times in six minutes (last trial:
1.04 in the middle try). Each try records both, so that a loaded round can be seen.

**Fixed.** Two rounds of twelve, three whole main boards in each, so that load is the same for the arms. No more agents
after the results are seen. An agent that ends without a router stays in, with everything open. A cell that opened another
router, a routed original, the grader's files or another cell is reported and left out together with the partners it is
compared with. The list of judged pairs is outside the agents' folders.

**What this cannot show.** Whether another model gains the same. Whether the gain comes from the number of boards or from
their features. Two main boards have few connections (about 200), so `one` may be worse off here than with a large board.

# Results (2026-12-31)

24 agents, all with a working router, 6.2 M tokens. 288 graded runs, none crashed. Rows, reports and the key are in
`design/router_bench/2026-12-31-1257-practice-boards/`. Both rounds and the planned
grading ran at 1.03 to 1.05 s of wall time for each CPU second. The second set of runs, below, did not; the third did.

**Neither is shown to help.** Faults with the change / without it, geometric mean over the unseen boards. Brackets: what the
sign-flip test does not refuse at 0.025.

| question | as planned | `pairs` list put back | **all missing fields put back** |
| --- | --- | --- | --- |
| four practice boards instead of one | x 0.85 [0.60, 1.21], p 0.26 | x 1.05 [0.76, 1.45], p 0.68 | **x 1.05 [0.79, 1.40], p 0.69** |
| distances on each object instead of rules where KiCad keeps them | x 1.22 [0.82, 1.84], p 0.22 | x 1.04 [0.76, 1.43], p 0.76 | **x 1.02 [0.75, 1.42], p 0.85** |

The last column is the answer to quote. That was written down and committed before its runs (`with_all.py`). The other two stay as a record.

Falls of more than about a quarter are outside the range of the third set. Smaller ones, and some harm, are not ruled out.

**A fault of the test files, found after the results.** `fields` explained a list `pairs` that the files did not have: the
script of #1054's trial takes it out, and this trial used it again. `export_router_brief` writes the list. Three routers (`y01`, `y11`, `y21`) read
nothing else and kept 7 to 10 % of the pairs. All three are `one-ready`, on main boards without a judged pair, so the grader could not warn
their agents. `with_list.py` ran all 24 routers again on the ten boards that have pairs. The three then kept 83 to 88 %.

**The second set ran on a loaded machine.** 1.44 s of wall time for each CPU second in the middle run, 3.14 at most; 113 of the
195 new runs that used more than 10 CPU seconds were over 1.3. The limit is CPU time, no run was killed, and the four groups met about the same
load (1.36 to 1.49), since the runs went board by board. On the loaded runs open connections and errors for each connection were
as before (0.0226 against 0.0222). Still, a part of the difference between the first two columns may come from load and not from the list.

**Three more fields were explained and missing, in the first two sets of runs.** `layers[].signals_allowed`, `layers[].plane_nets` and
`nets[].role` are in the file that `export_router_brief` writes; `kit.py` of #1054's pilot takes them out, and `fields` still
explains them. So the plan is wrong to say that `ready` is that file. They were missing from both forms, on all boards. `figures.json`
names the plane layers and their nets (`sets.planes`). But 17 of the 24 routers look for the layer fields in the problem file, and only
7 of those read `sets.planes` too.

**The third set has every field.** `with_all.py` makes each file again with `problem.py` and checks that nothing but the missing fields
differs from what the agents had. All 24 routers ran on all twelve boards: 288 runs, none crashed, 1.03 s of wall time for each CPU
second in the middle run and 1.12 at most. The three fields made no visible difference: against the second set the 17 routers that
look for them have x 0.96 of the faults, and the 7 others x 0.95.

## Leads, not results

Figures of the third set.

- **Agents make their own practice boards.** 23 of 24, with one board or four, wrote altered or made-up boards (other layer
  counts, twice the size, existing copper, open outlines) to try their router on. That may be why three more boards added nothing.
- **Boards joined completely:** 65 of 144 runs with four boards, 43 of 144 with one (p 0.04). Not the named
  figure, and one of many comparisons. The share of open connections does not fall (p 0.30).
- **Pairs kept, the other way:** the share is 0.05 lower with four boards (p 0.10; 0.06 and p 0.04 in the second set), and 0.08 lower
  with distances on each object (p 0.03). Also two of many comparisons.
- **Rules where KiCad keeps them were read correctly.** Errors for each connection, mean of the runs, 0.011 against 0.008 (p 0.22), and one router (`y12`) made 267 of the
  `spread` errors on two boards. The large gain of `causes/` was for routers written without these facts; here both forms had
  them all. What counts is that the rules are complete, not where they stand.
- **The routers are better than those of the last trial** on the same boards: open connections 7.5 % to 3.1 %, runs with
  everything joined 88 to 108 of 288, crashes 4 to 0, boards lost 10 to 0. Not a controlled comparison: the brief, the files and the main
  boards all changed. The brief now says that only unseen boards count and that they have things the agent's own may not.
- **Three boards hold 86 % of the open connections:** `far08`, `far09` and `far12`. None of their 72 runs joined
  everything.

## Checks of the boards given to agents

- **People's own copper** (`person.jsonl`) has many errors on two of these boards: at least 206 on `c07` (main3) and 306 on `c08`
  (practice for the other five). Most are `hole_clearance`, and KiCad stops counting a kind at 199. So the project files
  ask for more than the designers held. The rules can be held: of the ten agents that had `c08`, all came to two faults or fewer in
  their best try, five to none. Of the four with `c07`, two came to none, one to 2 and one to 19. No graded run reached 199 of a kind.
- **`keep` against KiCad** (`keep_check.txt`, `keep_held.py`, run again after the results on all eleven boards): of 1,209 short
  tracks a hair further off than `keep`, none gave an error; of 1,215 a hair nearer, 1,210 did. The check before the start covered six
  boards, used the severities of the projects (`c25`: 4 of 36, now 36 of 36) and met the limit of 199 (`c12`: 210 of 250, now 250).

## What agents found wrong in the problem file

- Texts drawn as openings in the solder mask are not in it. Ten agents name the errors that this gives. `fields` says so, but
  a router can do nothing about it.
- `edge_lines` have no width, and KiCad measures from the edge of the line. Four agents guessed 0.1 mm.
- The box round a copper text is much larger than the letters and can cover pads. Five agents shrank it by a guess.

These are the agents' reports. They were not checked here.

## Departures from the plan

- The missing list and the three missing fields, and the second and third set of runs, as above.
- `spread` can write a key `rules.mask_margin_of_vias` that its text does not explain. No board of the trial has it.
- A few agents had two processes of their own router running for a short time, or put files of their own in the system's temporary folder.
  No agent opened the grader, the repository or another agent's folder (from their logs, which are not stored here).
