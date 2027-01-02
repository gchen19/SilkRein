# Deviations from the pre-registration (#645)

## 2026-12-23, written before the first paid call

The owner approved the cheaper start: one circuit (`afe4ch`, 42 parts), Opus, arms P and A only, about $12.

1. **Lower caps.** Each arm stops at $5.65 instead of $14, the same for both, so arms and judging
   together stay near the approved amount. If an arm hits this cap its session is kept and can be resumed
   at the registered cap once the owner agrees; an unfinished sheet is then not graded as the arm's result.
2. **Order.** This cell runs alone, before the rest of stage 1. It counts as that stage-1 cell and
   decides nothing by itself.

Known before the run: the prototype behind arm P was tried on this circuit while it was being built, with
positions taken from an earlier drawing. Arm P's agent is not shown that drawing, but the tool has met the circuit.

## 2026-12-23, after both arms finished and before the first judge call

3. **Two controls, not four.** One circuit gives only two sheets, so only two different identical-image
   controls exist. The rule "more than 1 false preference voids the batch" is kept, but it is weaker here.

## 2026-12-23, after the first cell was judged and before any further paid call

The owner approved the other 11 P–A cells of stage 1 (5 Opus, 6 Sonnet) with a hard limit of $45. The outcome of the first cell was
known. Prompts, drawing tool, models, checker, judges and decision rule are unchanged.

4. **Left out for now:** the Haiku arms, and every comparison with S, R and K. The primary question does not use them.
5. **Lower caps:** Opus $5.65 per arm, Sonnet $3.00; for the 89-part circuit $9.00 and $5.00. Always the same for P and A of a cell.
   At most $34 for the arms together, the rest is kept for judging. `harness/run_cells.py` starts a cell only if it fits.
6. **Isolation added.** The first cell's agents left pictures and netlists of `afe4ch` in the shared `/tmp`. Every arm now gets
   its own empty `/tmp` and cannot see the other arms' directories or the published results. The first cell ran without this; its transcripts show no
   arm reading the other's files.
7. **Order:** largest circuit first, two cells at a time, the two arms of a cell together. An arm that fails counts as it stands; none is rerun.
8. **Judging in two batches,** one per caller, each with 4 controls.

## 2026-12-23, the owner asked for this while the 11 cells were being drawn

Known at this time: the first cell's verdict, and that one of the 11 cells had finished (its cost, not its sheets). No further sheet had been
graded or judged. The owner's reasons: model judges may be biased; what a person needs from a sheet may be looser than what the judges ask;
time and money to make a sheet matter too.

9. **The owner is a second, separate judge.** Same pairs, in a blind ballot: sides drawn at random, names, costs, times, gate results and the model
   judges' verdicts withheld until the ballot is finished. For each pair: which sheet is better (left, right, no real difference), and for each sheet whether it is good enough
   to use as it is. Two of the pairs come back later with the sides swapped, to measure how steady the answers are.
   - Not blind enough to count: `afe4ch` drawn by Opus. The owner has seen both sheets with their arms named. It is left out of the owner's score.
   - Imperfect everywhere else: having seen that pair, the owner may recognise an arm's style.
   - The owner's wins are counted like the panel's (tie = half) and reported beside it, never pooled with it.
   - **The registered rule stays on the panel.** If the owner's verdict points the other way, that is reported as a conflict and the owner decides, as the
     pre-registration already says for the owner's own rules.
10. **"Good enough" counts on its own.** For each arm: the share of its sheets the owner would use as they are. A panel win between two usable
   sheets is a preference, not a failure of the loser.
11. **Effort is scored for every arm,** as medians and per cell: wall time, draw-look turns, output tokens, all tokens, dollars, and dollars per sheet that passes the gate.
   P and A of a cell run side by side with the same cap, so their times are comparable. Times of different cells are less so, since the machine is shared.
   Among pairs where the owner finds both sheets usable, the cheaper and the faster arm is reported. This is descriptive: no threshold was registered.
12. **Limit: the judges may prefer a style, not a better sheet.** Every judged pair has the same netlist, so the judges compare only how equivalent
   drawings look. All three are models of one vendor and may share a taste from similar training data. In the first cell they marked P down for
   joining nets by name and for sideways clamp diodes, which is partly convention. So the owner's ballot has an "equally good" answer, and the results list every pair
   where the panel had a preference and the owner had none. A panel win on such a pair is reported as a style preference, not as a better sheet.
13. **One cell started later, with a lower cap.** The smallest circuit with Opus was not started: its two caps of $5.65 did not fit under the $34 limit for the
   arms ($24.29 was spent at that moment). It had never run. It is run now with $4.40 per arm, before any grade or verdict of the 11 cells was read.
14. **The owner's ballot was composed before any new verdict was read:** 11 pairs and 2 swapped repeats, all 24 sheets having passed the gate. SHA-256 of its sealed key:
   `6c2c2854ccc84e7a27af8c5ce13d0f7ebe7729a6d74a24632bbcf5c04bb5347f`. The key, the panel's verdicts and the effort table are published after the owner has voted.
   Known tell: the drawing tool prints no "GND" text under ground symbols, which the owner was told about the first pair.

## 2026-12-23, after the owner's vote

15. **One owner vote corrected after the arms were revealed.** On Sonnet's rs485_node the vote (A) and the one-sided reason given for it, written blind, pointed
   to different sheets. Asked, the owner said the other sheet (P) was meant, by a tiny margin. Both tallies are published; no rule outcome depends on it.
16. **The fault counts are not registered.** `harness/faults.py` was written after the owner's comments were read, to count what they name.
17. **The prototype changed after stage 1.** `arms/sheet_tool.py` now lists the owner's drafting faults in its report (`drafting_faults`), read from the rule files of
   #366 and #673; `SHEET_REPO` names a checkout that has them. No stage 1 sheet was drawn with it. A later round has to register the new tool and its commit.
