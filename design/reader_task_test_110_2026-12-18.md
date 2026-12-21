# Reader-task test for schematic legibility (#110 part C): plan

Status: **plan, revised 2026-12-20.** Steps 1–3 and human session 1 have run. Where this plan and
`experiments/reader_task_110/PREREGISTRATION.md` disagree, the pre-registration holds:

- **Time is the primary measure and accuracy is secondary.** In session 1, time separated label soup from
  shipped and accuracy did not (`experiments/reader_task_110/PILOT.md`).
- **The model reader is dropped** (at ceiling in both conditions, with no reading time). Decision rule 3 is
  withdrawn, and the human crossover carries part C.
- **The label-soup crossover is a calibration floor, not a target.** It is established if the soup is
  slower within circuit on at least 4 of 5 circuits after the period correction. Session 2 is not before
  2026-12-27.
- **The next study** is shipped vs a datasheet-style reference drawing (#437). It asks how much reading
  time real structure saves. It is recorded but not yet pre-registered.

The rest of this file is the original plan.

## Why this test, after parts A and B

Three human ballots so far measured *preference* ("which drawing is better"):

| ballot | what differed | human | what it showed |
|---|---|---|---|
| #68 (SR-3281) | SR-3000 placement / crystal motif | 35 head / 1 / 0 | every reason named the crystal convention |
| #90 (SR-3432) | label-clearance nudges | 0 / 36 TIE / 0 | sub-visible changes; the judge still picked head 26 times |
| #118 (SR-3598) | one injected defect per pair | clean side on 33 of 39 | defects are seen; the part-A salience floor could not tell which |

Preference says what a reader *likes*. A schematic exists to be *read*: to find what a pin is wired to,
which cap decouples which rail, what sets a feedback ratio. Part C measures that directly: correctness and
time on concrete questions, on base and head drawings of the same circuit. A layout change that moves
neither is not a legibility improvement, however the rulers or the judge score it.

## What the test measures

For one sheet, a reader answers about 10 questions. Each answer is graded **correct / wrong** and
**timed** (seconds from the question appearing to the answer being submitted). Per sheet:
`accuracy` (share correct) and `median seconds per correct answer`.

### Questions are generated from the netlist, not written by hand

Handwritten questions would leak the author's view of the drawing into the test. Every question is
generated from **kicad-cli's netlist of the emitted sheet**, so:

- the answer key is mechanical. Answers are reference designators, pin names, values or net names,
  graded by set equality after normalisation;
- base and head of one circuit get **the same questions with the same answers**. `build_project`'s
  `netlist_partition` already proves the two drawings carry the same connectivity; the generator refuses
  a pair where the two netlists differ;
- questions are seeded and reproducible.

Question families (each sheet draws a fixed mix, at most 3 of any family):

| family | example | answer |
|---|---|---|
| pin neighbours | "Which parts connect to U1 pin TXD?" | set of refdes |
| net members | "List every part on net VBUS." | set of refdes |
| rail of a part | "Which supply rail powers U2?" | net name |
| decoupling | "Which capacitors sit between U1 VDD and GND?" | set of refdes |
| value in context | "What is the value of the resistor from FB to GND?" | value |
| path | "Name the parts on the path from J1 pin 2 to U1 pin PA9." | ordered refdes |

Answers are typed free text, not multiple choice, so options cannot cue the reader. A family is used only
where its ground truth is unambiguous from the netlist. For example, "decoupling" means a capacitor with
one pin on the part's power net and the other on GND, and the question is dropped if there is none.

## Which sheets

Pairs must differ in **placement or motif**, not text nudges: #90 showed that nudges are invisible, so a
reader-task test on them would only measure noise. Three groups:

1. **Positive control: the instrument must detect a known-large difference.** The shipped sheet against
   the same circuit drawn as *label soup*: every connection made by a net label, no wires, parts in
   reference order on a grid. No preference ballot is needed to know which is harder to read. **If the
   test cannot separate these, it cannot measure anything, and part C stops there** (decision rule 1).
2. **Real placement changes with a known human preference.** The SR-3000 base/head pairs from #68
   (human 35 to 0 for head). Does the preferred drawing also read faster or more accurately? This links
   part C to the preference ballots.
3. **Real changes with no human verdict yet.** Sheets whose shipped selection moved in a recent PR
   (#129 moved lt8640 and opamp_noninverting). Here the test can say something the ballots have not.

About 8 circuits per human session: 2 positive control, 4 from group 2, 2 from group 3.

## Design: the memory problem

There is one human reader. A reader who has answered "what connects to U1 TXD" on base remembers it
on head, so a within-circuit comparison in one sitting measures memory, not the drawing. The design
deals with this in three ways:

- **AB/BA crossover with a washout.** Session 1 shows each circuit in one condition: half base, half
  head, chosen at random and sealed. Session 2, **at least 7 days later**, shows each circuit in the
  other condition. Learning makes session 2 faster across the board, but it does so equally for
  base-second and head-second circuits, so the period effect is estimated from the data and removed.
  This is the standard crossover analysis.
- **Relabelled in session 2.** Reference designators and local net names are permuted consistently
  (R5 to R12, SDA_A to BUS2 and so on), and the questions are re-asked in the new names. The topology
  is the same and the drawing is the same, but answers cannot be recalled verbatim.
- **A model reader that has no memory** (next section) runs both conditions on every circuit, with
  repeats. It carries the statistical weight; the human sessions anchor it.

### The model reader

Claude (Opus, through the API, `--key-file`, `--max-usd` on every run, the key never exported) gets
the rendered PNG and the same questions, and answers each question in a fresh call. It is graded by the
same key. It has no memory between calls, so it can read base and head of every circuit, three times
each, in either order.

The model reader is **not** assumed to read like a human. It is adopted only if it agrees with the human
on the direction of the base/head difference (decision rule 3). Like the judge, it is a **gate, never a
search objective** (SR-1743): it scores PRs and does not steer selection.

Time is not comparable for the model; for it only accuracy, and the number of questions it hedges or
refuses, count.

## Ballot mechanics

This reuses the #118 kit (`experiments/human_anchor_sch3_3598/`: build, seal, ballot page, scorer):

- One sheet at a time, full screen, at the same render scale for base and head. Zoom and pan are
  allowed, as in KiCad, and logged.
- One question at a time under the sheet. The timer starts when the question is shown and stops on
  submit. "Can't tell" is a valid answer and counts as wrong.
- The page never says which side a sheet is. The base/head mapping, the relabelling map and the answer
  key are sealed outside the repo until both sessions are in, as in the earlier ballots.
- Answers are saved locally as JSON, and only coded results are committed.

Human time: 8 sheets × 10 questions at about 20–40 s each comes to roughly 30–45 minutes per session,
two sessions.

## Decision rules (pre-registered with the numbers fixed before any answer)

1. **Instrument check.** If the positive control does not show the shipped sheet both more accurate (or
   equal) and faster for the human in both periods, and more accurate for the model reader, the test is
   too insensitive. Part C is closed as not measurable with this instrument, and the result is written
   up as such.
2. **Group 2 (the SR-3000 pairs).** For each pair report Δaccuracy and Δseconds (head minus base) after
   the period correction. The human's 35-to-0 preference is *supported by reading* if head is at least
   as accurate and faster on most pairs, and *preference only* if neither moves. Either outcome is a
   result.
3. **Adopt the model reader as a PR gate only if** its base/head direction agrees with the human's on
   the positive control and on at least 3 of 4 group-2 pairs. Then large sch_gd changes (placement or
   motif, above part A's measure) get a reader-task run in addition to the judge. If it disagrees, it is
   not used, and the human result stands alone.
4. **No result changes a tier, weight or golden by itself.** A finding becomes an issue, with its own
   gate train, judge run and eyeball check.

With 8 circuits per human the sign test needs 7 of 8 to reach p < 0.05. Human results on group 2 are
therefore read as direction plus effect size, not as significance. The model reader (8+ circuits × 2
conditions × 3 repeats) is where a significance claim can be made.

## Steps and cost

| step | what | spend |
|---|---|---|
| 1 | question generator from the netlist, with tests: same netlist gives same questions; relabelling is consistent; the generator refuses a pair whose netlists differ | none |
| 2 | label-soup renderer for the positive control; ballot page with per-question timer, extended from the #118 kit | none |
| 3 | model-reader pilot on the positive control only: does it separate label soup from shipped? | ≤ $3, `--max-usd 3` |
| 4 | pre-registration commit: sheets, question seed, decision-rule numbers, sealed mapping | none |
| 5 | human session 1; at least 7 days later, session 2 | ~2 × 40 min of the reader's time |
| 6 | model reader on all pairs (8+ circuits × 2 × 3 repeats) | ≤ $15, `--max-usd 15` |
| 7 | score, then RESULTS.md against the pre-registration | none |

Step 3 is the go/no-go before any human time is spent. If the model cannot tell label soup from a
shipped sheet, the plan is revisited before step 4.

## What this plan does not cover

- More than one human reader. Crossover plus the model reader is the workaround; a second reader would
  be stronger, and the kit supports one without change.
- Hierarchical, multi-sheet designs. Questions would have to cross sheet boundaries. The first run is
  flat sheets only.
- PCB readability. That is a separate lane.
