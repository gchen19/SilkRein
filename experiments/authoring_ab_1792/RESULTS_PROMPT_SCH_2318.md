# SR-2318: what the engineer's criteria in `judge_schematic.md` change (re-judge under the amended prompt)

This is the schematic twin of SR-2145 / SR-2180. The second human anchor (SR-2301) found the engineer judging schematics on
four things the prompt didn't rank. ee801ac5 writes them into `prompts/judge_schematic.md` (and the
`_absolute` variant):

- **priority 1:** "wires through pins or *across a part's body*";
- **priority 2:**
  - text over *another part's body or a wire of a different net* is serious;
  - text that only touches its own symbol (a power name against its own arrow, a value against its own part's lead) is a minor flaw;
  - a reference/value close to its part beats one moved clear but far away;
- **priority 3:**
  - common circuits in their usual form (an LED with its resistor, a divider, a decoupling capacitor at its pin);
  - wires where a short wire would do, rather than net labels standing in for them.

Re-judged with the same images and sealed keys:

| set | judges | old ballots | new ballots |
|---|---|---|---|
| round 4: 22 schematic pairs (3 jittered controls) + 2 identical controls (`~/silkroute-eval-data/r4_sch_pairs`, symlinks) | D1 panel, STD + MIR | `judging/r4_api/run_a` + `d1_m` (+ `ctrl_identical*`) | `judging/r4_api/s2_std` + `s2_mir` (+ `s2_ctrl_*`) |
| drift check: 131 pairs, 16 identical controls (SR-2301) | Opus, both orders | `judging/drift_2026-10-30/` (PR SR-2311) | `judging/drift_2026-10-30_s2/` |

406 ballots, 0 failures, **$6.06** (cap $15).

## Against the engineer

Both anchor ballots, schematic pairs only, with identical controls excluded. Each cell is agree / tie-move / opposite side.

| | anchor 1 (SR-2139, 7 round-4 pairs) | anchor 2 (SR-2301, 20 drift pairs) | total (27) |
|---|---|---|---|
| Opus, old prompt | 3 / 4 / 0 | 11 / 6 / 3 | 14 / 10 / 3 |
| Opus, new prompt | 5 / 2 / 0 | 10 / 9 / 1 | **15 / 11 / 1** |
| panel, old | 5 / 2 / 0 | — | |
| panel, new | 4 / 3 / 0 | — | |

The new prompt removes 2 of Opus's 3 opposite-side calls against the engineer (t_filter now goes the
engineer's way: "the 10nF sits right beside the capacitor, only touching its own lead, which is a minor flaw")
and gains one exact agreement. On anchor 1 the panel loses one: b1_pair_03, which the engineer and the old
panel gave to the right side, is a TIE now. **The movement is in the right direction but small, and 27 pairs can't
separate it from noise.** The anchor-2 categories were picked from the *old* prompt's uncertainty, which
biases that column toward change.

## On the drift pairs

| comparison | old prompt (now / TIE / old) | new prompt | panel changes | Opus position consistency |
|---|---|---|---|---|
| now vs m1 (86) | 63 / 17 / 6 | 62 / 13 / 11 | 16 (2 opposite) | 79 → 83 of 94 |
| now vs r6 (29) | 5 / 11 / 13 | 9 / 10 / 10 | 11 (2 opposite) | 27 → 29 of 37 |

- **SR-2310's regression shrinks to even** (13–5 for round 6 → 10–9). That agrees with the engineer, who called 6 of the 8
  kit pairs a TIE. The reasons now call a name crossed by its own arrow "a minor flaw" and decide on whatever else differs.
  SR-2310 stays a real but cosmetic defect.
- **The month stays a clear gain** (62–11). Six pairs move to the month-old drawing and one away from it. Two are
  values today's drawing moved away from their part (t_filter, bq25622_charger). Two are a power name over its own
  arrow on sheets where nothing else differs (mcu_reset_supervisor, vdda_bead_filter). One is `+3V3` names crowding
  no-connect markers (mcu_decoupling_congestion), and one is a wire through the OUT label (opamp_inverter).

## On round 4 (the recorded rounds' instrument)

The panel keeps 20 of 22 verdicts: 1 opposite side (b1_pair_20, afe4ch E4_opus vs E_opus, LEFT → RIGHT) and 1 to TIE
(b1_pair_03). The schematic gate cells stay at 0 of 7. Controls: panel and per-judge false preferences 0, as before.

**One cost:** on these large multi-block sheets, position consistency falls for Opus (21 → 17 of 22) and Fable (19 → 16);
Sonnet is unchanged (15). The new criteria give more things to weigh on a dense sheet, and the judges weigh them less
steadily across the two orders. On the small drift sheets it rises instead (Opus 79 → 83, 27 → 29). The panel
and both-orders rules absorb it (an inconsistent judge votes TIE), but it means a round judged with the new prompt has
slightly more TIEs on IC-sized sheets.

**Confabulation on identical images doesn't rise.** Single ballots that picked a side on an identical control: old 6 of 44,
new 5 of 44 (round-4 controls 4 → 5 of 12, on b1_pair_19, the 108-px drawing, and b1_pair_21; drift controls 2 → 0 of 32).
One new-prompt reason on b1_pair_21 invents "an extra XTAL_R net label" on one side, which is the new criterion being
over-applied. The old prompt drew the same number of invented differences on the same two images.

## Reading

The issue's bar was "keep if agreement with the engineer rises and the controls stay clean". Both are met, the first
only just: opposite-side calls 3 → 1 and exact agreement 14 → 15 of 27, with controls clean. The clearest effect is the
intended one: own-symbol touches stop deciding pairs. That moves SR-2310 from a 13–5 regression to an even split and lines the
judges up with the engineer's stated rule. Against that, it is noisier on dense sheets (position consistency down 3–4 of 22).

**Recommendation:** keep it, as a new instrument from round 7 on. Rounds 1–6 and the SR-2301 drift ballots stay on the old
schematic prompt (sha in each run's `api_run.json`). Run the next drift check on both prompts once more (≈ $3 extra) so
the change is calibrated on a second month.

Per-pair detail: `judging/r4_api/s2_analysis.md`, `judging/drift_2026-10-30_s2/old_vs_new.txt`,
`judging/drift_2026-10-30_s2/anchor_human/score_s2.md`.
