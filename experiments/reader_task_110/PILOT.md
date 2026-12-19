# Reader-task pilot (#110 part C, step 3): does the model reader separate label soup from shipped?

Status: **result.** The answer is **no**. Accuracy is at ceiling in both conditions, so step 4
(pre-registration) should not go ahead as the plan stands. `design/reader_task_test_110_2026-12-18.md` says
what happens in that case: "If the model cannot tell label soup from a shipped sheet, the plan is revisited
before step 4."

## What ran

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

## Results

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

## Grader bug found and fixed during the pilot

The first exploratory report counted a bare-number answer ("470") as a hedge. `is_hedge` stripped
non-letters and treated the empty remainder as no answer, so 6 correct answers were graded as hedges.

- `is_hedge` now tests for an empty answer before stripping.
- `report` regrades every logged row that carries its key.
- `test_grader_rejects_wrong_answers_and_flags_hedges` pins the fix.

The numbers above are regraded. Pilot v1 had no bare-number answers, so its grades never depended on the
bug.

## Go / no-go for step 4: **no-go as planned**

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

## Not verified

- No human has used the ballot page. A headless Chrome run clicked through a 2-sheet kit and confirmed
  that answers, per-question times and the view log export. Times in a headless run are 0, because the
  run uses virtual time.
- The effort-high run is one repeat on two circuits. The token gap is a direction, not a measurement.
- The cost figures are computed from usage at list prices, not read from an invoice.

## Reproduce

Run from the repo root with `PYTHONPATH=kicad_mcp`. Outputs go to `~/silkroute-eval-data/reader_task_110/`;
raw call logs, questions and keys stay there and are not committed.

```
kicad_mcp/.venv/bin/python experiments/reader_task_110/build_reader_ballot.py sheets crystal_load_caps ldo_3v3_board flasher_astable usb_front_end_c
kicad_mcp/.venv/bin/python experiments/reader_task_110/model_reader.py run --key-file <key file> --max-usd 3 --circuits crystal_load_caps,ldo_3v3_board --repeats 3 --run pilot_v2
kicad_mcp/.venv/bin/python experiments/reader_task_110/model_reader.py report --run pilot_v2
```
