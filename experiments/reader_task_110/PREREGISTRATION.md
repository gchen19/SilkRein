# Reader-task test (#110 part C): pre-registration for session 2

Committed 2026-12-20, **before any session-2 answer exists**. The session-2 kit this covers is build
`d75324500ba7` (`build_reader_ballot.py kit --session 2`). Session 1's results and the changes made after it
are in `PILOT.md`. This file revises `design/reader_task_test_110_2026-12-18.md`. Where the two disagree,
this file holds.

## What session 2 is

- **Circuits.** The same 5 circuits as session 1: crystal_load_caps, ldo_3v3_board,
  mcu_decoupling_congestion, flasher_astable, usb_front_end_c.
- **Conditions.** Each circuit is shown in the condition session 1 did not show it in (AB/BA crossover).
  Session 1 showed 2 shipped sheets and 3 label-soup sheets; session 2 shows 3 shipped and 2 soup.
- **Relabelling.** Every sheet is relabelled: reference numbers and local net names are permuted, and
  reference prefixes are kept. The drawing is otherwise the same.
- **Questions.** 40 questions: session 1's question specs, minus the 7 value questions the new rules drop.
  The list is in `PILOT.md`.
- **Reader and page.** The same reader on the same ballot page, one question at a time, each timed.
- **Date. Not before 2026-12-27**, at least 7 days after session 1 (2026-12-20).

## Measures

- **Primary: time.** For each circuit, the median seconds per question over the questions both sessions
  asked of it (same question id).
  - Every answered question counts, whether right, wrong, a hedge or misread.
  - Time with the page hidden is already subtracted by the page.
  - A question unanswered in either session leaves that circuit's common set.
- **Secondary: accuracy.** Strict and lenient (`reader_questions.grade`), with misread value questions left
  out of the lenient count, and the median seconds per lenient-correct answer.
  - Accuracy is reported, but it decides nothing.
  - Session 1 showed it near ceiling in both conditions (`PILOT.md`).

## Analysis

`score_human.py`, unchanged in method from the commit that adds this file:

- **Raw Δ per circuit** = median(soup) − median(shipped).
- **Period effect.** With d = t(period 1) − t(period 2), the period effect is
  π = (mean d over shipped-first circuits + mean d over soup-first circuits) / 2.
- **Corrected Δ per circuit** = raw Δ − π when soup came first, and raw Δ + π when soup came second.
- **Sign test.** A one-sided sign test across circuits on the corrected Δ, reported with its p.

## Decision rule

**The calibration floor is established if the soup is slower than shipped within circuit, after the
period correction, on at least 4 of the 5 circuits.**

- 4 of 5 is a pre-set threshold, not a significance claim: the one-sided sign test gives p = 0.19 at 4/5
  and p = 0.031 at 5/5. Both numbers are reported.
- **If the floor is not established,** a one-reader stopwatch cannot see even label soup within circuit at
  this size. Then part C does not go on to compare real drawings with this instrument. The result is
  written up as that, and the plan is revisited (the plan's decision rule 1).
- **No result changes a tier, weight or golden by itself** (the plan's decision rule 4).

## What the label-soup comparison is for

- **Label soup is the calibration floor, not a target.** It is a bad last resort: every connection made
  by a label, with no wires and no structure. No drawing the emitter ships should look like it, and
  beating it says nothing about a sheet being good.
- **Its only job is to calibrate the stopwatch.** It shows that the timing instrument detects a difference
  everyone agrees is there, within circuit, after the period correction, with this one reader.
- **The question that matters comes next:** how much reading time does real structure save?

## The model reader is dropped

- **The decision.** The plan made the model reader (Claude, one fresh call per question) the significance
  carrier. It is dropped from part C.
- **Why: accuracy is at ceiling.** In the pilot (`PILOT.md`) it scored 189/189 on shipped sheets and
  186/189 on label soup, so accuracy does not separate the conditions.
- **Why: it has no reading time.** Its effort does not track difficulty: the median output was 20–23
  tokens per answer in both conditions at effort low, and the soup took fewer tokens at effort high.
- **What carries part C now.** The human timing arm, with the crossover.
- **The plan's decision rule 3** (adopt the model reader as a PR gate) is withdrawn.

## The next study (recorded, not yet pre-registered)

- **The comparison:** the shipped sheet against a **datasheet-style reference drawing** of the same
  circuit. Issue #437 builds those drawings: symbols shaped as the datasheet draws them, and the
  datasheet's reference-design motif.
- **What it measures:** per question, how much slower the shipped sheet reads than the reference
  drawing.
- **How it is read:** a question family or a region that is slow on the shipped sheet points at the
  structure the emitter is missing, such as a motif, a comb or a fanout. That makes the reader-task test a
  map of where structure would save reading time, not a single pass/fail.
- **What is left open:** the circuits, the questions, the decision numbers and the date. They are
  pre-registered in their own commit, after session 2 is scored and before any answer to that study
  exists.
