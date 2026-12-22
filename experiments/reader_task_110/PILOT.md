# Reader-task pilots (#110 part C): model reader, then human session 1

Status: **two results.**

- **Model reader: no.** It is at ceiling on label soup and on the shipped sheet, and it has no reading
  time. It is dropped from part C (below, and `PREREGISTRATION.md`).
- **Human, session 1: time separates the conditions; accuracy does not.** Time is part C's primary
  measure from here on. Session 2 completes the crossover; `PREREGISTRATION.md` fixes how it is read.
- **Session 2 is in `RESULTS_S2.md`:** soup slower on 5 of 5 circuits after the period correction
  (p = 0.031), taken 4 hours after session 1 instead of the pre-registered 7 days, so it is a deviation run.

## Human pilot, session 1 (2026-12-20)

### What ran

- Kit `kit_s1` from `build_reader_ballot.py kit --session 1`: 5 circuits (crystal_load_caps,
  ldo_3v3_board, mcu_decoupling_congestion, flasher_astable, usb_front_end_c), each shown in ONE
  condition, chosen by the seeded AB/BA coin: 2 shipped sheets and 3 label-soup sheets, 47 questions.
- One reader, the ballot page, one question at a time, each timed from display to submit.
- Scored by `score_human.py`. Raw answers and the sealed key stay in the data store; only the coded
  numbers below are committed.

### Results

| condition | questions | strict | hand-coded / lenient | median s per question | median s per correct |
|---|---|---|---|---|---|
| shipped | 20 | 14/20 | 17/20 | 13.8 | 12.9 |
| label soup | 27 | 20/27 | 22/24 (3 misread) | 24.3 | 28.3 |

Per sheet, median seconds per question:

| sheet | condition | strict | lenient | median s |
|---|---|---|---|---|
| mcu_decoupling_congestion | shipped | 7/10 | 8/10 | 13.0 |
| ldo_3v3_board | shipped | 7/10 | 9/10 | 14.4 |
| crystal_load_caps | soup | 7/9 | 7/8 | 17.3 |
| flasher_astable | soup | 4/8 | 6/7 | 26.8 |
| usb_front_end_c | soup | 9/10 | 9/9 | 29.2 |

Per question family, median seconds per question (shipped vs soup), lenient accuracy in brackets:

| family | shipped | soup |
|---|---|---|
| decoupling | 14.5 s (2/3) | 20.7 s (2/2) |
| net_members | 16.1 s (3/5) | 26.9 s (7/7) |
| pin_neighbours | 20.3 s (6/6) | 31.0 s (7/9) |
| rail_of | 13.4 s (2/2) | 15.5 s (2/2) |
| value | 9.3 s (4/4) | 18.7 s (4/4) |

The soup was slower in all 5 families. Every soup sheet was slower than both shipped sheets.

### How the answers were graded

- **Strict** is the grader as session 1 shipped it. It counted 13 answers wrong.
- **Hand-coded.** The coordinator read every wrong answer:
  - 5 were correct answers with notes around them:
    - two refsets prefixed "(GND) so, …";
    - a refset prefixed "all to GND: …";
    - a value with a remark after it (the remark called the question a bad test, see below);
    - "3v3" for the rail +3V3.
  - 3 value questions were answered with a reference designator instead of a value. These are left out
    as misread questions, not graded wrong.
  - 5 genuine misses remain: a soup pin-neighbour question, two shipped net-member questions, a shipped
    decoupling question (11 of 12 capacitors listed), and a soup part-neighbour question.
- **Lenient** is the new grader (`reader_questions.grade(..., names)`). It reproduces the hand coding
  exactly: 17/20 and 22/24, with the same 5 misses and the same 3 misreads. Its rules:
  - in a refset or path answer, only the tokens that are reference designators on the sheet count;
  - a rail name without its leading '+' is accepted when the sheet has no net of the bare name;
  - a value answer is graded by its one value-shaped token;
  - a value question answered only with reference designators is `misread`.

  `score_human.py` reports strict and lenient side by side.

### Caveats

- **Each circuit was seen in one condition only.** This session compares different circuits, so circuit is
  confounded with condition. The soup circuits include the two largest sheets (flasher_astable,
  usb_front_end_c), which would be slower to read in any drawing. Session 2 shows each circuit in the
  other condition; only the within-circuit comparison removes this.
- **The split is 3:2** (3 soup sheets, 2 shipped), set by the seeded coin. Session 2 is 2:3.
- **One reader, one sitting**, and the first sheets also carry the learning of the page itself.
- **The reader flagged one question as a bad test.** flasher_astable asked for the value of "the
  capacitor between Q1 pin 3 and Q2 pin 1". Both capacitors on the sheet are 10uF, so the answer does
  not require finding the right one. The generator now drops such questions (below).

### Conclusions

1. **Time separates the conditions and accuracy does not.** Accuracy is high in both conditions (shipped
   85 %, soup 92 % lenient), and its small difference runs against the soup being harder, on different
   circuits with different questions. The median time per question is about 1.8× longer on the soup, and
   the soup is slower on every sheet and in every family. **Time is the primary measure; accuracy is
   secondary.**
2. **The model reader is dropped from part C.** It is at ceiling in both conditions, and it has no
   reading time to measure (median 20–23 output tokens per answer in both).
3. **Session 1 cannot establish the calibration floor on its own**, because of the confound. That is what
   session 2 is for (`PREREGISTRATION.md`).

### Changes for session 2

- **Value questions** say "Give the value (e.g. 10uF), not the reference designator." The page asks for
  reference designators only and no notes where a question asks for parts.
- **A value question is dropped when it does not require locating the part.** That is the case when two or
  more parts of the asked kind sit on the candidate nets and share one value, or when every part of that
  kind on the sheet has one value (`value_without_locating`).
- **Session 2 asks session 1's question specs again**, minus the dropped ones: same ids, specs and keys,
  with the text re-rendered and the names relabelled. Questions dropped, per circuit, all of them value
  questions:

  | circuit | session 1 | session 2 | dropped | why |
  |---|---|---|---|---|
  | crystal_load_caps | 9 | 8 | q08 | the only crystal on the sheet |
  | ldo_3v3_board | 10 | 8 | q05, q09 | the only resistor; the only LED |
  | flasher_astable | 8 | 6 | q06, q08 | both capacitors are 10uF (the question the reader flagged, and its twin) |
  | mcu_decoupling_congestion | 10 | 8 | q05, q08 | all four pull-ups are 10K |
  | usb_front_end_c | 10 | 10 | none | |

  On the 40 questions the new rules still ask, session 1 reads: shipped 16 questions, 13/16 lenient,
  median 15.3 s; soup 24 questions, 20/22 lenient (2 misread), median 25.6 s.
- **Relabelling keeps the whole reference prefix.** The first session-2 build kept only the first letter,
  which turned LED1 into L11 (an inductor's letter) and Cl1 into C5. A ref now keeps everything before its
  trailing number: LED1 becomes LED11, Cl1 becomes Cl5, Cvcc becomes Cvcc5.
- The kit builder refuses to rebuild a kit whose `answers/` already holds answers. `sheets` keeps a
  circuit's recorded questions unless `--new-questions` is passed.
- Reproduce: `build_reader_ballot.py kit --session 2` builds the kit (it prints every dropped question),
  and `score_human.py` scores whichever sessions have answers, plus the crossover once both do.
- **Kit `kit_s2`**: 5 sheets, 40 questions, each circuit in the condition session 1 did not show, every
  sheet relabelled and re-rendered at session 1's dpi. Every key is re-derived from the relabelled sheet's
  own netlist, and `leaks()` passed on the page.

## Model-reader pilot (2026-12-18)

The rest of this file is the model-reader result, unchanged except for headings.

Status: **result.** The answer is **no**. Accuracy is at ceiling in both conditions, so step 4
(pre-registration) should not go ahead as the plan stands. `design/reader_task_test_110_2026-12-18.md` says
what happens in that case: "If the model cannot tell label soup from a shipped sheet, the plan is revisited
before step 4."

### What ran

- **Sheets.** `build_reader_ballot.py sheets` re-emits each circuit's committed sch_gd golden
  (`golden.emit_fixed` under its recorded combo, refused unless canonical = golden). `label_soup.py` then
  draws the same circuit as label soup: parts unrotated on a grid in reference order, every pin on a
  2.54 mm stub ending in a label, no wire between parts, no power glyph, no frame.
- **Checks on every circuit used here.** The soup's kicad-cli netlist equals the shipped one: same parts
  and values, same pin partition, same name on every net the shipped sheet names. Nets KiCad auto-names are
  compared by pins only. Soup ERC has 0 errors, and its warnings are the same set as the shipped sheet's
  (`footprint_link_issues` only, or none).
- **Render scale.** Both sides are rendered at one dpi per circuit: the judge harness's rule, so the
  shipped sheet's longer edge is at least 1400 px. Renders are in
  `kicad_mcp/renders/schematic/2026-12-18/reader_task_110_<circuit>/`.
- **Questions.** `reader_questions.py`, seed `110:reader-task`, at most 3 per family and up to 10 per
  sheet. Both conditions get the same questions, and every key is re-derived from the soup's own netlist.
- **Reader.** `model_reader.py`, `claude-opus-5-5`, one fresh call per question: system prompt + PNG + one
  question, structured output `{answer, cant_tell}`, graded by the same grader as the human ballot.
  System prompt and image are cached across calls; that saves cost and carries no state. No refusal
  fallback is configured, because a fallback model would be a different reader. There were no refusals.
- **Cost cap.** `--max-usd` is checked before every call at that call's worst case. Spend below is
  computed from billed usage at list price.

### Results

Accuracy is correct answers out of questions. The repeats are separate runs.

| run | circuit | shipped (per repeat) | label soup (per repeat) | hedges | $ |
|---|---|---|---|---|---|
| pilot v1, effort low | crystal_load_caps | 10/10, 10/10, 10/10 | 10/10, 10/10, 10/10 | 0 | |
| | ldo_3v3_board | 10/10, 10/10, 10/10 | 10/10, 9/10, 9/10 | 0 | 0.31 |
| pilot v2, effort low | crystal_load_caps | 9/9, 9/9, 9/9 | 9/9, 9/9, 9/9 | 0 | |
| | ldo_3v3_board | 10/10, 10/10, 10/10 | 10/10, 10/10, 10/10 | 0 | 0.28 |
| exploratory, effort low | flasher_astable | 8/8, 8/8, 8/8 | 8/8, 8/8, 8/8 | 0 | |
| | usb_front_end_c | 10/10, 10/10, 10/10 | 10/10, 10/10, 9/10 | 0 | 0.27 |
| exploratory, effort high | flasher_astable | 8/8 | 8/8 | 0 | |
| | ldo_3v3_board | 10/10 | 10/10 | 0 | 0.12 |

**Pooled over all four runs: shipped 189/189, label soup 186/189. Total spend $0.98, against the $3 hard cap.**
No hedges and no refusals in any run. Every call ended `end_turn`.

How to read the rows:

- **Pilot v1** is the specified pilot. Both soup misses on ldo_3v3_board are the same question: "Going from
  net VIN to net GND through the parts in series…", key `[C1]`. On the soup the model answered
  `U1, R1, D1`, which reads the path VIN → U1 → +3V3 → R1 → D1 → GND. That is a defensible reading, so the
  question was ambiguous, not the reader wrong.
  - The fix: a path question now refuses rail endpoints, and it must also have exactly one chain when a chain
    may pass through an IC or a connector (`_loose_chains`).
  - `test_path_questions_refuse_rail_endpoints_and_a_route_through_an_ic` pins the fix.
  - With rail endpoints refused, neither pilot circuit has a path question left.
  - The v1 soup images used uniform grid rows. Every later run used the per-row grid, so its renders are
    smaller; the drawing is otherwise the same.
- **Pilot v2** is the same two circuits with the fixed generator. Both conditions are perfect.
- **Exploratory, effort low.** This run is beyond the specified pilot. It tests the obvious objection that
  the two pilot circuits are too small (5 and 7 parts):
  - flasher_astable (11 parts) is the strongest positive control in the corpus: the shipped sheet is
    wired, and its soup is a genuine puzzle of N1–N6 labels.
  - usb_front_end_c (9 parts) has a soup render 3024 px wide. The API downsamples it, so its scale is
    smaller than the shipped side's, which is a handicap for the soup.
  - The one miss is `J1, R2, U2` for "which other parts connect to U2 pin 3". U2 has a second pin on that
    net, so the model listed the part itself.
- **Exploratory, effort high.** One repeat, to see whether a reader that thinks separates the conditions in
  effort where it does not in accuracy. Median output tokens per answer:
  - flasher_astable: shipped 90, soup 74;
  - ldo_3v3_board: shipped 112, soup 90.

  The soup costs the model *less* work, not more.

The model shows no reading-time signal: at effort low the median output is 20–23 tokens in both conditions.

### Grader bug found and fixed during the pilot

The first exploratory report counted a bare-number answer ("470") as a hedge. `is_hedge` stripped
non-letters and treated the empty remainder as no answer, so 6 correct answers were graded as hedges.

- `is_hedge` now tests for an empty answer before stripping.
- `report` regrades every logged row that carries its key.
- `test_grader_rejects_wrong_answers_and_flags_hedges` pins the fix.

The numbers above are regraded. Pilot v1 had no bare-number answers, so its grades never depended on the
bug.

### Go / no-go for step 4: **no-go as planned**

1. **Decision rule 1's model half fails before any human time is spent.** The rule needs the model to be
   *more accurate* on the shipped sheet. It is at 100 % on both sides of every circuit except for single
   misses. The pilot circuits show no difference, and neither does the best wired control in the corpus.
2. **Why this happens, as far as the pilot can show.** Label soup turns connectivity into text matching:
   find every "N3" on the sheet. A vision model does that well and cheaply. Tracing a wire across a drawing
   is the harder visual task. On the effort-high run the soup took fewer output tokens than the shipped
   sheet. Accuracy on these question families, read by this model, measures whether the netlist is
   recoverable from the drawing. Both conditions make it recoverable.
3. **This is not evidence that label soup reads as well for a human.** The human's cost is search time,
   which the model reader does not have. The plan's human arm measures time. The model arm, which the plan
   relies on for significance, measures only accuracy, and accuracy is at ceiling.

What a revised plan would need before step 4, for whoever revisits it:

- A model-side measure that is not at ceiling. Candidates, untested:
  - accuracy at a fixed low resolution, the whole sheet at the vision limit with no zoom equivalent;
  - multi-hop questions, where an answer needs two or more nets chained;
  - larger sheets than any flat golden here.

  Each needs its own positive control run before it is trusted.
- Or drop the model reader as the significance carrier. That makes part C human-only: the timing arm,
  with the crossover. Its power is the 7-of-8 sign test the plan already names.

### Not verified

- No human has used the ballot page. A headless Chrome run clicked through a 2-sheet kit and confirmed
  that answers, per-question times and the view log export. Times in a headless run are 0, because the
  run uses virtual time.
- The effort-high run is one repeat on two circuits. The token gap is a direction, not a measurement.
- The cost figures are computed from usage at list prices, not read from an invoice.

### Reproduce

Run from the repo root with `PYTHONPATH=kicad_mcp`. Outputs go to `~/silkroute-eval-data/reader_task_110/`;
raw call logs, questions and keys stay there and are not committed.

```
kicad_mcp/.venv/bin/python experiments/reader_task_110/build_reader_ballot.py sheets crystal_load_caps ldo_3v3_board flasher_astable usb_front_end_c
kicad_mcp/.venv/bin/python experiments/reader_task_110/model_reader.py run --key-file <key file> --max-usd 3 --circuits crystal_load_caps,ldo_3v3_board --repeats 3 --run pilot_v2
kicad_mcp/.venv/bin/python experiments/reader_task_110/model_reader.py report --run pilot_v2
```
