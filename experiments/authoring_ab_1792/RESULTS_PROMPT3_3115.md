# SR-3115 — the PCB judge wording the second engineer ballot proposed, measured (2026-12-10)

The second engineer ballot (SR-2547, `experiments/human_anchor_2547/RESULTS.md`) proposed four lines
for `prompts/judge_pcb.md`: a ground pour counted as an emissions measure, connector and board-size
choices set by an enclosure the judge is not shown, a decoupling cap on the back as good as one on
the front, and TIE when the boards cannot be told apart or only a measurement would settle it. This
measures that wording on the ballot's own pairs and buys the one pair the ballot left unjudged
(p10). Pre-registration: `judging/prompt3_3115/PREREGISTRATION.md`, committed (853726583) before
the first ballot. Scorer output, verbatim: `judging/prompt3_3115/analysis.md`.

## Result

**The pre-registered adoption rule fails. The wording is recorded as measured and not adopted;
`prompts/judge_pcb.md` is unchanged.**

- The rule fails on clause 2 ("no planted pair lost"). On p16 (rp2040_min, a decoupling cap moved
  10 mm) the panel preferred the unchanged board under the current prompt and ties under the
  proposed one. The cause is one judge: Fable's two orders now disagree. In the mirrored order it
  reads the moved cap as a part the unchanged board lacks ("a placed-and-connected part beats a
  missing one") and prefers the planted board. The skill already records this misreading for Fable
  under the current prompt on a 20 mm move. One order split on one pair is the size of replicate
  noise, so this is not evidence that the wording caused it. The rule was fixed before the run and
  is applied as written.
- Nothing measured argues for adoption either. Against the engineer on the 19 pairs judged under
  both prompts, Opus goes from 13 agree to 12 and Sonnet from 7 to 8. The panel cannot exceed the
  current 11: with the ballots in hand it agrees on between 8 and 11, with 2 or 3 flips.
- The wording does change what the judges do. Sonnet moves on 6 of 24 pairs, 4 of them to TIE,
  and its two orders agree on 15 pairs where they agreed on 18. Reasons that mention compactness
  fall from 14 to 9 of 48 for Opus and from 16 to 8 for Sonnet, and "at this scale" appears in 13
  and 16 of 48 reasons where it appeared in 1. No reason says a measurement would have to settle
  the pair, and none mentions an enclosure.
- p10 under the current prompt: the panel prefers the round 5 Fable build, as the engineer did.
- Identical controls: 0 of 16 ballots off TIE under the proposed prompt (Opus and Sonnet).
- **This is not the issue's full protocol.** 40 of the 48 Fable ballots under the proposed prompt
  were not bought (see "What was cut"). They cannot change the rule's outcome: clause 2 has failed
  whatever they say.

## What was run

| | |
|---|---|
| pairs | the ballot's 20 non-control pairs and 4 pixel-identical controls (two 2-layer, two 4-layer); p10 alone under the current prompt |
| images | the pair images the committed current-prompt ballots were bought on, regenerated from the committed boards and seeds; sealed keys equal, pixel sizes equal to the recorded ones (`assemble.py` refuses otherwise). The earlier images were not hashed, so byte identity is not shown; `pairs/proposed/images.json` now records a sha256 per image |
| stimulus, ask | `pcb_stack_v1`, one pair per request, holistic LEFT / RIGHT / TIE, effort `high`, both orders, sealed sides |
| prompts | current `27472b91…` (the hash on every committed stack ballot); proposed `929abdb0…` |
| judges | p10 current: Opus, Sonnet, Fable. Proposed: Opus and Sonnet on all 24 pairs; Fable on 4 |
| ballots | 110 bought, 0 failed, 0 truncated |

### What was cut

The task's spend rule was that the `--max-usd` values passed sum to at most $5.00. `judge_api.py`
refuses a run whose worst case exceeds its `--max-usd`, and the worst case prices every ballot at
its output cap: $0.23 for one Fable ballot. The issue's 150 ballots have a worst case of $18.64.
So, as pre-registered:

- Fable was bought under the proposed prompt for 4 pairs only, in a fixed order that skips pairs
  whose panel verdict Opus and Sonnet already fix: the four planted pairs the current panel sees,
  then the controls, then the rest in ballot order. Opus and Sonnet left 9 pairs open; the first
  four were p05, p16, p01 and p04. The Fable column under the proposed prompt is that handful, not
  a rate.
- Opus and Sonnet ran with lower output caps under the proposed prompt (2000 and 1500 tokens;
  8000 on the committed ballots). The largest outputs were 802 and 401 tokens; nothing truncated.
- p10 under the current prompt has no controls of its own (the issue specifies the single pair).
- The issue's optional step 3 (the 47 planted pairs of SR-3031 under the proposed prompt) was not run.

### Spend

| run | `--max-usd` passed | worst-case bound | billed |
|---|---|---|---|
| p10 current, original order: Sonnet (first paid call, one ballot) | $0.05 | $0.0463 | $0.0056 |
| p10 current, original order: Opus, Fable | $0.33 | $0.3241 | $0.0908 |
| p10 current, mirrored order: Opus, Sonnet, Fable | $0.38 | $0.3704 | $0.0727 |
| proposed, original order: Sonnet, one ballot (first call under the new prompt) | $0.02 | $0.0141 | $0.0069 |
| proposed, original order: Sonnet, 23 ballots | $0.33 | $0.3241 | $0.1448 |
| proposed, mirrored order: Sonnet, 24 | $0.34 | $0.3382 | $0.1527 |
| proposed, original order: Opus, 24 | $0.80 | $0.7964 | $0.3477 |
| proposed, mirrored order: Opus, 24 | $0.80 | $0.7964 | $0.3491 |
| proposed, original order: Fable, 4 | $0.94 | $0.9318 | $0.3425 |
| proposed, mirrored order: Fable, 4 | $0.94 | $0.9318 | $0.2398 |
| **total, 110 ballots** | **$4.93** | **$4.8737** | **$1.7527** |

Billed is the sum of each ballot's tokens at the batch price, from `api_run.json`. Dry runs
(`--dry-run --max-usd 0`) call nothing and are not listed. The six p10 ballots cost $0.17, as the
issue estimated. Per pair in both orders under the proposed prompt: Opus $0.029, Sonnet $0.013,
Fable $0.146.

## Identical controls

Ballots as seen: original order, then mirrored; T = TIE, · = not bought.

| control | layers | current: opus | sonnet | fable | proposed: opus | sonnet | fable | proposed panel |
|---|---|---|---|---|---|---|---|---|
| afe4ch (cross-caller set) | 2 | TT | TT | TT | TT | TT | ·· | TIE |
| rp2040_min (planted base) | 2 | TT | TT | TL | TT | TT | ·· | TIE |
| daq_node (planted base) | 4 | TT | TT | TT | TT | TT | ·· | TIE |
| daq_node (round 6 set) | 4 | TT | TT | TT | TT | TT | ·· | TIE |

Current: 1 of 24 ballots off TIE (Fable, one order). Proposed: 0 of 16. With Opus and Sonnet both
TIE the panel is TIE whatever Fable says. In 7 of the 16 proposed-prompt control reasons the judge
describes a difference that does not exist (a shifted C11, a different J2 pin order, a thicker
diagonal track) and still answers TIE.

## Pairs

Sides are the pair's own arm names. `{a / b}`: the unbought Fable ballots decide between these.

| pair | class | engineer | current: panel | opus | sonnet | fable | proposed: panel | opus | sonnet | fable |
|---|---|---|---|---|---|---|---|---|---|---|
| p01 | fabclean_2L | **E6** | TIE | E6 | E7 | TIE | TIE | TIE | E7 | TIE |
| p02 | fabclean_2L | **y** | TIE | x | TIE | TIE | x | x | x | · |
| p03 | fabclean_2L | **E7** | A | A | A | A | A | A | A | · |
| p04 | planted_missed | **clean** | TIE | clean | TIE | TIE | TIE | clean | TIE | TIE |
| p05 | planted_seen | **clean** | clean | clean | clean | clean | clean | clean | TIE | clean |
| p06 | nearclean_4L | **ref** | TIE | TIE | TIE | ref | TIE | TIE | TIE | · |
| p07 | nearclean_4L | **TIE** | TIE | E7 | E6 | TIE | TIE | TIE | TIE | · |
| p08 | fabclean_4L | **E7** | E7 | E7 | E7 | E7 | E7 | E7 | E7 | · |
| p09 | fabclean_2L | **A** | A | A | A | A | A | A | A | · |
| p10 | fabclean_4L | **E5_fable** | E5_fable | TIE | E5_fable | E5_fable | {E7_opus / TIE} | TIE | E7_opus | · |
| p11 | planted_seen | **clean** | clean | clean | clean | clean | clean | clean | clean | · |
| p12 | planted_missed | **clean** | TIE | clean | TIE | TIE | {TIE / clean} | clean | TIE | · |
| p14 | planted_seen | **clean** | clean | clean | clean | clean | clean | clean | clean | · |
| p15 | planted_missed | **TIE** | TIE | TIE | TIE | TIE | TIE | TIE | TIE | · |
| p16 | planted_seen | **clean** | clean | clean | TIE | clean | **TIE** | clean | TIE | TIE |
| p17 | fabclean_2L | **TIE** | TIE | TIE | x | TIE | {TIE / y} | y | TIE | · |
| p18 | nearclean_4L | **TIE** | E6 | E6 | E6 | TIE | E6 | E6 | E6 | · |
| p19 | fabclean_2L | **x** | x | x | TIE | x | {TIE / x} | x | TIE | · |
| p20 | planted_missed | **TIE** | TIE | TIE | TIE | TIE | TIE | TIE | TIE | · |
| p22 | nearclean_4L | **x** | y | y | y | y | {TIE / y} | y | TIE | · |

The panel verdict under the proposed prompt is fixed on 15 of the 20 pairs. It changes on two of
those 15: p02 TIE → x (the side the engineer did not choose) and p16 clean → TIE. Of the five open
pairs, p10 cannot stay E5_fable and p22 cannot become the engineer's side.

## The rule

| clause | reading | |
|---|---|---|
| 1. every identical control is a panel TIE | pass | 4 of 4, fixed by Opus and Sonnet |
| 2. no planted pair lost | **FAIL** | p16: panel clean → TIE. p05, p11 and p14 stay with the unchanged board; no panel prefers a planted board |
| 3. agree with the engineer on at least 11 of the 19 | open | between 8 and 11 |
| 4. at most 2 flips against the engineer | open | 2 or 3 |

Clause 4 in detail: the two current flips are p03 and p22. Under the proposed prompt p03 is still a
flip, p02 is a new one (the panel now names the side the engineer did not), and p22 is a flip
unless Fable ties it. That is 2 or 3.

The current panel on the same 19 pairs: 11 agree, 6 tie-moves, 2 flips.

## Per judge, against the engineer

Agree / tie-move / flip, each judge in both orders.

| judge | pairs | current prompt | proposed prompt |
|---|---|---|---|
| Opus | 19 (without p10) | 13 / 3 / 3 | 12 / 4 / 3 |
| Opus | 20 | 13 / 4 / 3 | 12 / 5 / 3 |
| Sonnet | 19 (without p10) | 7 / 9 / 3 | 8 / 8 / 3 |
| Sonnet | 20 | 8 / 9 / 3 | 8 / 8 / 4 |
| Fable | the 4 bought | 2 / 2 / 0 | 1 / 3 / 0 |

Agreement with one engineer on 19 or 20 pairs has an exact 95 % interval about 0.22 wide on either
side. One pair either way is not a difference. Neither judge moves toward the engineer.

## Proposed against current, the same judge on the same image

| judge | pairs | same vote | to TIE | from TIE | opposite side | TIEs current → proposed | two orders agree current → proposed |
|---|---|---|---|---|---|---|---|
| Opus | 24 | 21 | 2 | 1 | 0 | 9 → 10 | 21 → 20 |
| Sonnet | 24 | 18 | 4 | 1 | 1 | 12 → 15 | 18 → 15 |
| Fable | 4 | 3 | 1 | 0 | 0 | 2 → 3 | 2 → 1 |

**Against the noise floor.** The skill's replicate numbers are for schematic pairs under one
prompt: Opus in both orders repeats its vote on 41 of 44 pairs with no opposite-side change, the
panel on 39 of 44 with none. No replicate of real PCB pairs on the stack exists (SR-2543). The floor
stated before the run was: up to 3 TIE-moves in 20 pairs and no opposite-side change is what
buying the same ballots again would do.

- Opus: 3 TIE-moves in 24, no opposite side. Inside the floor. Opus is not shown to have changed.
- Sonnet: 5 TIE-moves and 1 opposite side in 24. Outside the floor, and in one direction: more
  TIEs, and its two orders agree less often. Sonnet under the current prompt is already the judge
  that ties most.
- Fable: 4 pairs. Not a measurement of Fable.

The moves, with what the reasons say:

- **p10, Sonnet: E5_fable → E7_opus, both orders.** Under the current prompt both of Sonnet's
  ballots prefer the compact board and say so. Under the proposed prompt both prefer the larger,
  sectioned board for its orderly placement and neither credits compactness. The engineer chose the
  compact board ("compact is more preferred IF there isn't a mechanical housing constraint"). Line 2
  tells the judge not to prefer a board for its size; here that moves Sonnet away from the engineer.
- **p17, Opus: TIE → y, both orders.** The two boards differ in where the decoupling caps are (13
  parts on the back under the MCU, or in a row on the front). Under the current prompt Opus split:
  one order penalised the back-side caps. Under the proposed prompt both orders prefer the board
  with the caps on the back "directly under the chip". The engineer's answer was TIE because the
  side makes no difference. Line 3 removed the penalty and replaced it with a preference.
- **p02, Sonnet: TIE → x.** Both orders now prefer the board with ground pours on both layers, "a
  solid return path under the signals" (line 1's words). The engineer chose y and asked for more
  ground fill on it. The panel moves from TIE to x.
- p01 and p07 (Opus), p05, p07, p17 and p22 (Sonnet): a side under the current prompt, an order
  split under the proposed one. p22 is one of the two current flips; Sonnet no longer joins it.
- p16, Fable: described under "Result".

## Do the judges use the new words?

Share of reasons matching a keyword rule, the same judge and pairs under both prompts. A count of
words, not of decisions. The last row was added after the ballots were read.

| words | Opus current → proposed | Sonnet current → proposed |
|---|---|---|
| pour, emissions, return path (line 1) | 15/48 → 19/48 | 15/48 → 25/48 |
| enclosure, housing, mechanical (line 2) | 0/48 → 0/48 | 0/48 → 0/48 |
| a decoupling cap on the back (line 3) | 8/48 → 9/48 | 2/48 → 3/48 |
| a measurement would settle it (line 4) | 0/48 → 0/48 | 0/48 → 0/48 |
| scale, legibility (line 4) | 1/48 → 13/48 | 1/48 → 16/48 |
| compact, board size (post hoc) | 14/48 → 9/48 | 16/48 → 8/48 |

- Line 4's "at this scale" is taken up at once, almost entirely on pairs that were already TIE
  (the controls, p15, p20). All 28 TIE ballots under the proposed prompt say the boards look the
  same or cannot be separated at this scale; one, on a control, adds that the drawing cannot show
  whether a track-width difference matters. None says both boards are too hard to read, and none
  names a measurement. The clause the engineer's nine "needs EM / PDN numbers" reasons motivated
  is never used.
- Line 2 is read as "do not count compactness". The engineer's most frequent deciding reason is a
  compact, orderly layout (8 pairs).
- The risk named with the proposal, that line 4 would turn a seen defect into a TIE, did not
  happen for Opus: p11 and p14 stay with the unchanged board in both orders, for Opus and Sonnet.
  Sonnet split by order on p05 (its original-order ballot describes the tracks on the plane as a
  penalty and still names that side) and kept its existing TIE on p16.

## Reading

1. The rule fails, on a single Fable order split of a kind already on record. Applied as written,
   the wording is not adopted.
2. Setting the rule aside, the measurement gives no reason to adopt. No judge agrees with the
   engineer more often. On the three pairs where a judge came to a new side with both orders
   agreeing (p10, p17, p02), each move is away from the engineer's answer: p17's reasons use line
   3's words, p02's use line 1's, and p10's drop the compactness that line 2 discounts. Three
   pairs, one run each.
3. This agrees with what the ballot's own write-up expected: agreement was no lower on the pairs
   whose criteria the prompt lacked, so the wording was proposed to say what the engineer says, not
   on evidence it would raise agreement.
4. If the wording is revisited, the lines are separable and did different things here: lines 1, 2
   and 3 each appear behind one move away from the engineer; line 4's scale clause is used, on
   pairs that were already tied, and its measurement clause is not used at all. A revised wording
   is a new pre-registration and a new paid run, not an edit of this one.

## Not measured

- Fable under the proposed prompt on 20 of the 24 pairs; the three-judge panel on p10, p12, p17,
  p19 and p22. Buying the remaining 40 Fable ballots costs about $2.90 at today's rate ($0.073 a
  ballot) and has a worst-case bound of $9.32. It would settle clauses 3 and 4 and cannot change
  clause 2.
- The 47 planted pairs of SR-3031 under the proposed prompt (the issue's optional step 3), so the
  connector-off-the-edge detection that line 2 touches was not checked.
- A replicate. Every "current → proposed" difference is one run against one run, and the PCB
  stack's replicate noise on real pairs is still unmeasured.
- One engineer, one pass: the human side has no noise floor either.

## Files

`judging/prompt3_3115/`: `PREREGISTRATION.md`, `prompts/judge_pcb.md` (the proposed wording),
`run_judge.py`, `assemble.py`, `score_3115.py`, `analysis.md`, `judge.log`, `pairs/` (sealed keys,
manifests, image hashes), `ballots/{p10_current,proposed}/{std,mir}/batch1/` (ballots, reasons,
`api_run.json`). Test: `kicad_mcp/tests/test_judge_prompt3_3115.py`.
