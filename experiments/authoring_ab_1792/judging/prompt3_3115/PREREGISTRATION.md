# SR-3115 — the proposed PCB judge wording: pre-registration (2026-12-10)

Written and committed before any ballot of this measurement was bought. Nothing here is a result.
Decision on the spend (issue SR-3115, 2026-12-10): approved, hard cap $5.

## The wording, fixed

`prompts/judge_pcb.md` here is `experiments/authoring_ab_1792/prompts/judge_pcb.md` with the four
lines of `experiments/human_anchor_2547/RESULTS.md` ("Proposed prompt wording") applied verbatim.
The production prompt is not edited by this work.

| | system prompt sha256 (as sent, without the write-to-a-file sentence) |
|---|---|
| current (every committed stack ballot carries it) | `27472b914ca6623de1e893167436b3dd816de2d48ff7877571a3bfd59f6f21fb` |
| proposed | `929abdb08ab0e33791ec901b3847cd9552e7e1fd642abc7b03f02558c87c3a8b` |

`run_judge.py` refuses to submit unless the prompt it would send hashes to the proposed value.

One reading had to be chosen. Line 1 says it "replaces 'A ground pour is not a merit in itself.' in
priority 3; add to priority 2 after 'a solid ground return'". Applied as: the sentence is removed
from priority 3 and the new clause stands once, in priority 2 after "a solid ground return". Lines
2, 3 and 4 have one reading. The wording is not changed after a ballot is seen, whatever the ballots
say: the judge is a gate, not a search objective.

## Pairs and images

- **p10 under the current prompt** (`daq_node__E5_fable~E7_opus`, the one ballot pair with no judge
  verdict): composed by `compose_pairs.py --seed 3115 --controls 0` from the two committed arm
  boards' stacks. No controls of its own, as the issue specifies; the stack's controls under the
  current prompt are 0 preferences of 24.
- **Under the proposed prompt**: the ballot's 20 non-control pairs and 4 pixel-identical controls,
  one batch (`assemble.py`). The 19 judged pairs and the 4 controls are the pair images the
  current-prompt ballots were bought on (regenerated from the committed boards with the committed
  seeds; `assemble.py` refuses unless the sealed keys are equal and the pixel sizes are the recorded
  ones), so the prompt is the only thing that differs. Controls, fixed by rule: the two planted base
  boards against themselves (the ballot's own p13 and p21) and the first identical control of the
  cross-caller set on afe4ch and of the `r6_daq_fable` set — two 2-layer, two 4-layer.
- Stimulus `pcb_stack_v1`, one pair per request, effort `high`, both orders, sealed sides.

## What was cut, and why

The issue's protocol is three judges in both orders on all 24 pairs plus p10: 150 ballots, about
$4.25 at measured rates. The spend rule for this task is stricter than the estimate: every paid run
carries `--max-usd`, and the **sum of the `--max-usd` values passed may not exceed $5.00**.
`judge_api.py` refuses a run whose worst case exceeds its `--max-usd`, and the worst case prices
every ballot at its output cap: $0.23 for one Fable ballot at the usual 8000 tokens, against $0.062
measured. The full protocol's worst case is $18.64 at the usual caps, so it does not fit. What is
bought instead, in this order:

| step | judges | max_tokens | ballots | worst case |
|---|---|---|---|---|
| p10, current prompt, both orders | Opus, Sonnet, Fable | 8000 (as every committed ballot) | 6 | $0.74 |
| 24 pairs, proposed prompt, both orders | Sonnet | 1500 | 48 | $0.68 |
| 24 pairs, proposed prompt, both orders | Opus | 2000 | 48 | $1.59 |
| up to 4 pairs, proposed prompt, both orders | Fable | 8000 | 8 | $1.86 |
| total | | | 110 | $4.87 |

- **Cut: 40 of the 48 Fable ballots under the proposed prompt.** The three-judge panel is therefore
  not available on every pair. Where Opus and Sonnet give the same vote the panel verdict is that
  vote whatever Fable says; elsewhere the scorer prints the verdicts still possible.
- **Which pairs get Fable** (a fixed order, decided here; `pairs/proposed/fable_order.json`): the
  four planted pairs the current panel sees (p11, p14, p05, p16), then the four controls, then the
  remaining pairs in ballot order. A pair whose panel verdict Opus and Sonnet already fix is
  skipped. The first four that remain are bought. So the Fable column under the proposed prompt is a
  selected handful and is not a rate.
- **Lower output caps for Opus and Sonnet under the proposed prompt.** `max_tokens` is not shown to
  the model; it only truncates. In the 432 committed stack ballots the largest output is 775 tokens
  for Opus and 431 for Sonnet (Fable: 5656, which is why Fable keeps 8000). A truncated ballot is
  billed and left missing; it is reported and not re-bought unless the cap allows.
- The first paid call of each prompt is a single Sonnet ballot (the cheapest request there is), to
  see the harness and the prompt hash work before the rest is submitted. It is part of the counts
  above, not extra.
- Not run: the issue's optional step 3 (the 47 planted pairs of SR-3031 under the proposed prompt).

The ballots bought are a subset of the issue's protocol in the same `--out` directories, so the
missing Fable ballots can be added later by the same commands and nothing is bought twice.

## The adoption rule (the issue's example, made exact)

On the round-gate panel (three judges, both orders; a judge whose two orders disagree is a TIE; the
panel is two or more judges, else TIE) under the proposed prompt:

1. every identical control is a panel TIE;
2. no planted pair is lost: the panel still prefers the unchanged board on p05, p11, p14 and p16,
   and prefers the planted board on no planted pair;
3. the panel gives the engineer's answer on at least 11 of the 19 pairs judged under both prompts
   (the current count);
4. the panel is on the opposite side from the engineer on at most 2 of the 19 (the current count).

**Adopt only if all four hold.** With the Fable ballots cut, each clause reads `pass` (holds
whatever the unbought ballots say), `FAIL` (violated whatever they say) or `open`. Any `FAIL`: the
wording is recorded as measured and rejected. All `pass`: the rule is met. Otherwise the result is
"not adopted; open", with the ballots that would close it and their cost. The prompt file is not
edited in this PR in any of the three cases; adoption is the owner's step.

## What is reported beside the rule, and the noise floor

Not gates. For Opus in both orders (the per-PR guard instrument) and Sonnet in both orders, the
same images under both prompts:

- agree / tie-move / flip against the engineer, current and proposed;
- proposed against current: same vote, to TIE, from TIE, opposite side; TIE counts; how often the
  judge's two orders agree;
- single control ballots off TIE, current and proposed;
- how many reasons use the new lines' words, and every proposed-prompt TIE reason verbatim (line 4
  asks the judge to say which kind of TIE it is).

**Noise floor, stated before the run.** The skill's replicate numbers are for schematic pairs under
one prompt: Opus in both orders repeats its own vote on 41 of 44 pairs with 0 opposite-side changes,
the panel on 39 of 44 with 0. No replicate of real PCB pairs on the stack has been measured (SR-2543),
and on the stack a judge's two orders agree less often than on the old image. Scaled to 20 pairs
that is 1 to 3 votes moving to or from TIE with the prompt unchanged. So, for one judge: up to 3
TIE-moves in 20 and no opposite-side change is not distinguishable from buying the same ballots
again; an opposite-side change, or more than 3 TIE-moves in one direction, is read as the wording.
Agreement with one engineer on 19 or 20 pairs has an exact 95 % interval about ±0.22 wide either
side; a difference of one or two pairs in "agree" is not a difference.
