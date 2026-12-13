# SR-2108 — which blind-judge design is most trustworthy per dollar?

2026-10-14. Follow-up to SR-2082 (`RESULTS_API_JUDGING.md`). Same 44 round-4 pairs (38 scored, 6 controls),
same committed prompts, every design scored by `harness/analyze_designs.py` on the six pre-stated metrics.
Ballots under `judging/r4_api/<design>/`. Budget cap $60.

## Free analyses on the 402 existing ballots (before spending)

### A two-judge panel cannot resolve; one judge can

| panel (run_a) | vs in-session | vs run_a majority | TIEs of 38 | finals changed | gate |
|---|---|---|---|---|---|
| J1+J2+J3 (baseline) | 36 | — | 0 | 7 | 0 |
| J1+J2 (drop Fable) | 30 | 32 | **12** | 12 | 2 |
| J1+J3 | 32 | 37 | 7 | 10 | 1 |
| J1 Opus alone | 35 | **39** | 0 | 6 | 0 |
| J2 Sonnet alone | 32 | 35 | 0 | 9 | 2 |
| J3 Fable alone | 33 | 39 | 0 | 8 | 1 |

Dropping Fable to save 70 % of the cost is not an option by itself: two judges disagree on 12 of 38
scored pairs and the rule (>= 2 agree) turns each into a TIE. Opus alone reproduces the three-judge
majority on 39 of 44 and the in-session panel on 35 of 44, at one fifth of the panel's cost.

### Single-judge test-retest (run_a vs run_b, same image, same prompt)

| judge | agrees with itself | vs Opus | vs Sonnet | vs Fable |
|---|---|---|---|---|
| J1 Opus | 42/44 | — | 30 (12 flips) | 34 (7 flips) |
| J2 Sonnet (mirrored) | **43/44** | 30 (12 flips) | — | 30 (13 flips) |
| J3 Fable | 38/44 | 34 (7 flips) | 30 (13 flips) | — |

Sonnet is the most self-consistent judge and the one that most often says the OPPOSITE of the other
two (12–13 outright LEFT/RIGHT flips, not TIEs). It is also the only judge that sees the mirrored
image. Self-consistency is therefore not evidence of correctness here; whether this is a position
bias is what D1 measures (below).

### The unstable pairs

Ten of the 38 scored pairs do not get the same majority from the in-session panel and the three API
runs. Seven of them move *between* API runs (`b1_pair_10`, `b1_pair_22`, `b2_pair_11`, `b2_pair_12`,
`b2_pair_14`, `b2_pair_17`, `b2_pair_19`): five are PCB pairs between boards the deterministic gates
already call incomplete (1–5 unrouted), two are schematic E4-vs-E pairs of the same caller. The other
three (`b1_pair_20`, `b2_pair_09`, `b2_pair_20`) are stable within the API protocol and differ from
the in-session panel in every run — the API panel and the in-session panel are different
instruments, not one noisy one.

### The controls were not all controls

`b1_pair_19` is a **108 × 90 px** drawing of a two-pin connector sub-sheet (the round-4 composer
rendered a one-part sheet at page scale). Opus prefers one side of it in every run and names a
"wire loop" that is in both halves; with full-resolution crops it prefers the other side for the
opposite reason. That is a stimulus defect: at 108 px the 2.5 % control shrink changes the
rendering. `b1_pair_02` ("RIGHT is more compact") is the jitter being seen, three runs out of
three. The remaining control preferences (Fable on `b1_pair_21`, `b2_pair_05`) name differences
that do not exist. `compose_identical_controls.py` and `render_sheets.py --min-px` remove both
causes for every later round.

## Paid designs

Every run below is `harness/judge_api.py` on the same 44 pairs with the committed prompts at effort
`high` unless stated, three replicates where the design is cheap enough. STD is the round-4 panel
(`j1=opus, j2_mirrored=sonnet, j3=fable`), MIR its mirror complement (`j1_mirrored, j2, j3_mirrored`):
the same three judges, every one of them seeing the other orientation. `analyze_designs.py` puts every
ballot in the original frame before counting, so STD and MIR are directly comparable and STD+MIR is
"both orders" (D1). Agreement numbers are panel votes out of 44; "flips" are the pairs where two
designs say LEFT and RIGHT outright (a TIE on one side is not a flip).

### D1 — both orders: Sonnet has a position bias, Opus and Fable mostly do not

Position consistency = of the 44 pairs a judge saw in both orientations, how many got the same
verdict in the original frame.

| judge | consistency (runs a+m1) | (runs b+m2) | as-seen LEFT:RIGHT, original image | as-seen LEFT:RIGHT, mirrored image | false prefs on the 6 controls, original / mirrored |
|---|---|---|---|---|---|
| J1 Opus | 39/44 | 38/44 | 22:18 | 17:22 | 1, 1, 1 / 2, 2, 2 |
| J2 Sonnet | **27/44** | 31/44 | 29:14, 25:16, 27:15 | 22:16, 21:17, 21:17 | **5, 3, 4** / 0, 0, 0 |
| J3 Fable | 37/44 | 36/44 | 19:20 | 19:20 | 1, 1, 2 / 1, 1, 2 |

Opus and Fable follow the content when it is flipped (Opus 22:18 becomes 17:22). Sonnet prefers the
side it sees on the LEFT in both orientations and changes its verdict on 13–17 pairs when the picture is
mirrored; in the original orientation it prefers one side of 3–5 of the 6 controls. The round-4
protocol happened to put Sonnet on the mirrored image, where its lean coincided with the unjittered
side (0 false preferences), which is why SR-2082 measured it as the most self-consistent judge. It is
self-consistent about position, not content. Sonnet's low-effort ballots lean further (29:12).

Panel effect: STD alone agrees with its replicate 41–43/44 but with 1–3 outright flips; both orders
agrees 39/44 with **0 flips** and 6–7 TIEs. The close calls become TIEs instead of coin flips, and no
control draws a panel preference in any both-orders run (STD ×1: 0/6 in all three runs, MIR ×1: 1–2/6,
both: 0/6, 0/6). Cost $0.13 per pair.

### D2 — repeated sampling: ×3 buys two pairs of agreement for three times the cost

| design | replicate | agreement | flips | TIEs | $/pair |
|---|---|---|---|---|---|
| STD ×1 | STD_b, STD_c | 41, 43 | 3, 1 | 0 | $0.063 |
| STD ×3 (a+b+c) | MIR ×3 (m1+m2+m3) | 43 | 0 | 0 | $0.198 |
| both orders ×1 (a+m1) | both orders ×1 (b+m2) | 39 | 0 | 6–7 | $0.129 |
| both orders ×3 (all six) | both orders ×1 | 40–41 | 0 | 3 | $0.391 |

The ×3 majority differs from its own members on 0–3 pairs (run_a 0, run_b 3, run_c 1), and the pairs
where the ×1 replicates disagree (`b2_pair_12`, `b2_pair_14`, `b2_pair_17`, `b2_pair_13`) are the ones
both orders turns into TIEs. The two designs buy the same information; both orders reports it as a
TIE at two thirds of the price, ×3 reports a 2–1 split as a verdict. Six ballots per pair (both orders
×3) resolves three of the seven TIEs.

### D3 — panel composition: Opus alone, both orders, is the design per dollar

Single judges and sub-panels from the same ballots (one judge's cost is one third of a run's bill):

| design | ballots/pair | test-retest | flips | TIEs | control false prefs | vs STD panel | vs in-session | $/pair |
|---|---|---|---|---|---|---|---|---|
| STD panel ×1 | 3 | 41–43 | 1–3 | 0 | 0 (panel) | — | 36–37 | $0.063 |
| **Opus, both orders** | 2 | **41** | **0** | 3–4 | **0** | 39–40 (1 flip) | 35–37 | **$0.025** |
| Opus ×1 | 1 | 42 | 2 | 0 | 2 (every run) | 39 (3 flips) | 35–38 | $0.012 |
| Opus ×3 | 3 | 43 | 1 | 0 | 2 | 40 (2 flips) | 36 | $0.037 |
| Opus ×6 (both orders ×3) | 6 | 42–43 | 0 | 2 | 0 | 41 (1 flip) | 36 | $0.075 |
| Fable, both orders | 2 | 39 | 0 | 5–6 | 0 | 37–38 (1 flip) | 34–36 | $0.093 |
| Sonnet, both orders | 2 | — | — | **12** | 0 | 29–30 | 26 | $0.011 |
| Opus+Fable, both orders | 4 | 38 | 0 | 9 | 0 | 35 | 32–35 | $0.118 |
| Haiku, both orders ×1 (×3) | 2 (6) | 36–41 | 0 | 7–8 (3) | 0 | 32 (**9 flips**) | 27–28 | $0.001 ($0.002) |
| Opus+Sonnet+Haiku ×1 | 4 | — | — | 4 | 0 | — | 33 | $0.064 |
| Opus+Fable+Haiku ×1 | 4 | — | — | 3 | 0 | — | 34 | $0.064 |

Opus seen in both orders agrees with the three-judge panel as often as the panel agrees with itself,
never flips between its own replicates, and makes no control false preference, for 40 % of the
price of one panel pass. Its two false preferences as a single-order judge are the 108 px stimulus
(`b1_pair_19`, every run) and `b2_pair_05`; both orders cancels them. Fable buys nothing Opus does not
already have, at four times the price. Haiku in both orders is as self-consistent as the panel (36–41,
0 flips) and says the opposite of every stronger judge on 9 pairs; with no human anchor there is no
way to tell a cheap consistent judge from a cheap consistently-wrong one, so it cannot be the gate.
Sonnet is a position detector.

### D5 — rubric judging: the final verdict IS the first non-TIE criterion

Each judge gave a LEFT/RIGHT/TIE per criterion in the prompt's priority order (schematic:
connectivity, text, flow; PCB: manufacturable, electrical, craft) and then the final verdict, 264
ballots over two runs.

| fold of the criteria | equals the final verdict |
|---|---|
| lexicographic (first criterion that is not TIE) | **263 / 264** |
| majority of the three | 248 / 264 |
| first criterion alone | 235 / 264 |
| all three criteria point the same way | 210 / 264 |

The rubric is the holistic verdict, decomposed after the fact: test-retest 41/44 (2 flips), the same
as STD, agreement with STD 42–43. It costs 22 % more ($0.077 per pair) and the per-criterion ballots
make MORE control false preferences (Opus 2–3, Sonnet 3–4, Fable 1–2 of 6 against 2/0/1 holistic): a
judge asked for three sub-verdicts finds three differences. Rejected.

### D7 — many pairs in one context: the in-session setup is the noisy one

One request per (judge, batch) with all 22 pairs in the context, `--max-tokens 16000`, two runs.

| | agreement | flips |
|---|---|---|
| context run 1 vs run 2 | **32 / 44** | 11 |
| context vs STD (three runs) | 31–34 | 9–13 |
| context vs both orders | 29–31 | 7–9 |

At $0.044 per pair it is the cheapest panel design and the least reliable by a wide margin: it
disagrees with itself on a quarter of the pairs and flips outright on a quarter. This is the setup the
in-session rounds (1–4) used, and it explains the 36–37/44 agreement between the in-session and the
API panels without needing a difference in judges: the in-session panel was a context judge. Rejected,
and the earlier rounds' ballots should be read with this noise floor.

### Pixel-identical controls: the confabulation floor

`compose_identical_controls.py` composed the LEFT side of each of the 6 controls with itself (verified
equal after trim); STD judged them twice ($0.39 + $0.44).

| judge | false preferences on 6 identical pairs (run 1 / run 2) | on the 6 jittered controls (STD a/b/c) |
|---|---|---|
| J1 Opus | 2 / 1 | 2 / 2 / 2 |
| J2 Sonnet (mirrored) | 1 / 1 | 0 / 0 / 0 |
| J3 Fable | 0 / 1 | 1 / 1 / 3 |
| panel | **0 / 0** | 0 / 0 / 0 |

The rate on identical images is the rate on jittered ones, so the 2.5 % jitter is not what the judges
see (only `b1_pair_02`'s reason names it). The false preferences are confabulations: on `b1_pair_19`
(108 px) Opus and Sonnet each find a wire or a label the other side lacks, on `b2_pair_05` Opus says
"nearly identical" and then decides on an ADC route it "seems" to see, and Fable finds "stray anchor
dots" on one side of `b1_pair_21`. A single judge invents a difference on 1 in 4–6 identical pairs;
the >= 2-agree panel rule and both-orders each take that to 0 in every run measured. Identical
controls therefore measure the judge, jittered controls measure the composer, and a batch needs the
identical kind to certify its panel. (The pre-registration for round 5 has to say which kind it
uses; that amendment is the user's.)

### D4 — effort: `high` stays; `low` saves 15 %, `max` costs 10× and truncates

One judge at a time, one order, 44 pairs per level (`max` was bought twice: at 8000 tokens it
truncated 52–61 % of ballots, at 24 000 it still truncated 7 of 44 Opus and 12 of 44 Sonnet ballots).

| judge | level | vs `high` (flips) | `high` vs its own replicate | control false prefs (of 6) | vs in-session | $/pair |
|---|---|---|---|---|---|---|
| Opus | low | 41 (3) | 42 (2) | 2 | 35 | $0.010 |
| Opus | medium | 39 (4) | | 3 | 34 | $0.011 |
| Opus | high | — | | 2 | 35–36 | $0.012 |
| Opus | max (24k) | 24/24 on the 24 pairs it answered | | 1 of 2 | 21/24 | **$0.144** |
| Sonnet | low | 41 (1) | 39 (3) | 3 | 28 | $0.005 |
| Sonnet | medium | 41 (2) | | 4 | 30 | $0.005 |
| Sonnet | high | — | | 5, 3 | 27–32 | $0.006 |
| Sonnet | max (24k) | 20–22/24 | | 0 of 2 | 22/24 | $0.095 |
| Fable | low | 38 (3) | 38 (4) | **4** | 31 | $0.026 |
| Fable | high | — | | 1 | 33–35 | $0.045 |

Effort is not the confound. Each judge's `low` ballots agree with its `high` ballots as often as
`high` agrees with itself, so the in-session rounds' unrecorded effort did not move verdicts. `low`
saves only 15 % for Opus because the image, not the reasoning, is the bill; Fable at `low` makes four
control false preferences against one. `max` is the same verdicts at 10–12× the price and cannot be
bought complete with the batch API's token ceilings. Keep `high`.

### D6 — absolute scoring: a 1–10 scale on one side at a time cannot see the pairs

Each side cut out at the divider and scored alone (per criterion and overall, 1–10), the pair's
verdict from the higher overall score. 264 side-ballots per run, two runs.

| | value |
|---|---|
| test-retest, panel | 35 / 44 (0 flips) with **16 TIEs** in each run |
| vs the STD panel | 23–25 / 44 |
| control false preferences, per judge | Opus **5 / 6** both runs, Fable 3–4, Sonnet 1–2; panel 2–3 of 6 |
| TIEs per judge | Opus 11–13, Fable 11–12, Sonnet 16–17 |
| $/pair | $0.136 (two requests per pair per judge) |

A judge scoring one drawing gives the same drawing's twin a different integer on 5 of 6 controls
(Opus), and gives the two different drawings of a real pair the same integer a third of the time.
The scale's granularity is coarser than the differences between the arms, and the position effect
it removes was never the problem for Opus or Fable. Rejected.

## The table

Same 44 pairs, same metrics. Test-retest is panel agreement between two independent runs of the
design; "flips" are outright LEFT/RIGHT reversals. Control false preferences are per judge over the 6
jittered controls (panel in bold). Gate = round-4 cells where E4 >= A, of 14 (the recorded verdicts
say 1). The round-4 protocol is the first row.

| design | ballots/pair | test-retest (flips) | TIEs | control false prefs | position consistency | vs in-session | gate | $/pair | verdict |
|---|---|---|---|---|---|---|---|---|---|
| STD ×1 (round 4) | 3 | 41–43 (1–3) | 0 | 2/0/1, **0** | — | 36–37 | 0–1 | $0.063 | baseline |
| D1 panel, both orders | 6 | 39 (**0**) | 6–7 | 0/0/0, **0** | 39 / 27 / 37 | 33–35 | 1–2 | $0.129 | **round gate** |
| D2 ×3, one order | 9 | 43 (0) vs MIR ×3 | 0 | 2/0/0, **0** | — | 35–36 | 0 | $0.198 | no: a 2–1 split is a verdict |
| D1 × D2 (both orders ×3) | 18 | 40–41 vs D1 (0) | 3 | 0, **0** | 40 / 30 / 41 | 34 | 1 | $0.391 | no: 3× for 3 TIEs |
| D3 Opus, both orders | 2 | 41 (**0**) | 3–4 | **0** | 38–39 | 35–37 | 1–2 | **$0.025** | **per-PR guard** |
| D3 Opus ×1 | 1 | 42 (2) | 0 | **2** | — | 35–38 | 0 | $0.012 | no: confabulates on controls |
| D3 Haiku, both orders | 2 | 36–41 (0) | 7–8 | 0 | 33–34 | 27–28 | 0 | $0.001 | no: contradicts every stronger judge on 9 |
| D3 Opus+Sonnet+Haiku / Opus+Fable+Haiku | 4 | — | 3–4 | **0** | — | 33–34 | 0 | $0.064 | no gain over STD |
| D4 Opus `low` | 1 | 41 vs `high` (3) | 0 | 2 | — | 35 | 1 | $0.010 | no: −15 % for nothing |
| D4 Fable `low` | 1 | 38 vs `high` (3) | 0 | **4** | — | 31 | 2 | $0.026 | no |
| D4 `max` (24k tokens) | 1 | = `high` where answered | 0 | — | — | — | — | $0.10–0.14 | no: 10×, truncates |
| D5 rubric | 3 | 41 (2) | 0 | 2–3/3–4/1–2, **0–1** | — | 34–37 | 0–1 | $0.077 | no: = holistic, 263/264 |
| D6 absolute | 6 | 35 (0) | **16** | 5/1–2/3–4, **2–3** | — | 24–27 | 2–3 | $0.136 | no |
| D7 many-in-context | 3 | **32 (11)** | 0–1 | 0–1, **0** | — | 31–34 | 1–2 | $0.044 | no: the in-session noise |
| identical controls, STD | 3 | — | — | 2/1/0 and 1/1/1, **0/0** | — | — | — | $0.065 | the floor |

Every design puts the round-4 gate at 0–3 cells of 14: E4 beats A nowhere a reader can see, under
any judge design. That verdict is not an artefact of the protocol.

## Recommendation

**Round 5 and later rounds: D1** — the three judges, each seeing the image and its mirror, one
pass, effort `high`, one pair per request, pixel-identical controls (at least 4 per batch, drawings
rendered to a long edge of >= 1400 px), the >= 2-agree rule on each judge's both-orders vote.
$0.13 per pair, **about $5.70 per 44-pair round**; a second pass (another $5.70) only when a cell's
verdict rests on one vote. Report the vote split per cell. A TIE is a result, not a failure: 6–7
of 44 pairs are close calls and the round-4 protocol decided them by a coin flip.

**Every sch_gd / placement / wiring PR: Opus, both orders**, on the sheets the PR changed, with
identical controls. $0.025 per pair, about $1 per PR; exercised live on this PR's branch (5 changed
goldens from a recent main diff: head 2, tie 2, base 1, controls 0/4, $0.21). The recipe and its
reading rules are `.claude/skills/judge-schematic/SKILL.md`.

**What it means for earlier rounds.** Rounds 1–4 were judged in-session, many pairs per context:
D7 shows that design agrees with itself 32/44 with 11 flips, so the earlier rounds' ballots carry
a quarter-of-the-pairs noise floor and must not be mixed with round-5 ballots. Round 4 is already
re-judged under D1 (run_a + d1_m here: gate 1 of 14, the same verdict). Rounds 1–3 would need their
pair images re-composed (`compose_pairs.py`) and judged under D1 before any cross-round claim;
about $5.70 per round. **Done in SR-2131** (`RESULTS_REJUDGE_R1_R3.md`, $15.20): rounds 1–4 now sit on one
instrument; every recorded headline stands, 15 of 89 pairs are closer than recorded.

**Two decisions that are the user's, not this issue's:**

1. **Anchor set.** (Labelled 2026-10-18 — see "The anchor ballot" below; this paragraph is
   the pre-labelling state.) There was no human ballot on any of these pairs. SR-1743 and
   `PREREGISTRATION_R3.md` recommend a human spot-check that has not happened, and the "human"
   references in `design/authoring_approach_evidence_2026-09-29.md` are hand-drawn reference
   drawings, not judgments (SR-1555 has none). Every metric here is
   self-consistency; a ~20-pair blind set labelled by the user would say whether Opus-both-orders
   (41/44 stable) or Haiku-both-orders (36–41/44 stable, opposite on 9) is the one that is right.
   Without it, the recommendation rests on the three strongest models agreeing with each other.
2. **Control pre-registration.** The round-5 pre-registration says jittered controls; the data
   says jitter is invisible and identical controls measure what matters (the judge's confabulation
   floor). Switching needs an amendment before the round, and the amendment should also say how a
   TIE counts in a gate cell.

## The anchor ballot (SR-2139, 2026-10-18)

The user labelled the 22-pair anchor kit — 9 pairs where Opus-both-orders and Haiku-both-orders
disagree, the 5 pairs the panel called TIE, 6 agreed pairs drawn with a fixed seed, and 2
pixel-identical controls — blind, in standard orientation, one pass, with a one-line reason per
pair. Ballot: `judging/r4_api/anchor_human/batch1/` (`kit.json` beside it says which pair is which);
breakdown: `harness/anchor_breakdown.py`. No API spend.

**Both controls: TIE.** The human's confabulation floor is 0 of 2.

**Agreement with the human on the 20 real pairs** (agree / moved to or from TIE / opposite side):

| judge | schematic (7) | pcb (13) | all 20 |
|---|---|---|---|
| Fable both orders | 5 / 2 / 0 | 7 / 5 / 1 | **12 / 7 / 1** |
| Sonnet both orders | 5 / 2 / 0 | 6 / 6 / 1 | 11 / 8 / 1 |
| D1 panel | 5 / 2 / 0 | 6 / 6 / 1 | 11 / 8 / 1 |
| Opus both orders | 3 / 4 / 0 | 5 / 7 / 1 | 8 / 11 / 1 |
| Haiku both orders | 2 / 4 / 1 | 3 / 5 / 5 | 5 / 9 / **6** |

**What the human did that the judges do not: call TIE.** 10 of 20 real pairs are TIE on the human
ballot (schematic 4 of 7, PCB 6 of 13) against 3 for Opus, 6 for the panel and 1 for Haiku, with
reasons like "both are illegible", "both don't work", "both have text problems and lack of intent of
wiring". Every disagreement between the human and the three strong judges but one is of this kind:
the judge ranks two drawings the human finds equally bad (or equally fine), it does not prefer the
drawing the human rejects. The prompt's "if there is no real difference, answer TIE" is read far
more narrowly by the models than by the engineer.

**The one outright flip is the same pair for all three strong judges**: `b2_pair_03`, rp2040_min
PCB, E4_sonnet (left) vs A_sonnet (right). The human and Sonnet prefer E4_sonnet for its 45°
traces; Opus, Fable (hence the panel) prefer A_sonnet; Haiku agrees with the human here. Haiku
flips on 5 more PCB pairs and one schematic pair.

**The 9 Opus-vs-Haiku disagreements — the question SR-2108 could not answer — go to Opus.** The
human picked a side on 5 of them; Opus and the panel match 4 of the 5 (`b1_pair_18`, `b2_pair_08`,
`b2_pair_10`, `b1_pair_03`), Haiku matches 1 (`b2_pair_03`). On the other 4 the human says TIE.
Haiku's 9 contradictions are Haiku's; the skill's "Haiku is not a judge" stands on a human vote now.

**The 5 panel TIEs**: the human agrees on 3 and picks a side on 2 — `b1_pair_10` (afe4ch PCB,
E4_sonnet over A_sonnet: "vertical/horizontal wiring is nonconventional instead of shortest path")
and `b2_pair_13` (rp2040_min PCB, E_sonnet over E4_sonnet: "USB port is clearly misplaced on
left"; Fable alone had that side).

**The 6 agreed pairs**: the human agrees on the 2 schematic pairs and on `b2_pair_22`, and says TIE
on the 3 remaining PCB pairs that every judge decided — "both are illegible" (`b1_pair_09`), the
ground pour "should be based on EMI/EMC and manufacturability" (`b1_pair_11`), connector placement
"should be decided by mechanical design constraints" (`b1_pair_13`).

**Gate cells in the set** (E4 ≥ A, 6 cells): human 1, Opus 1, panel 1, Haiku 0. Same verdict.

**A criterion gap on PCB, which is the user's to close.** The human's PCB reasons invoke 45° or
curved traces over orthogonal jogs (4 pairs, "impedance problems from the bend"), decoupling caps
close to the IC, connector placement as a mechanical decision and a ground pour as an EMC decision.
`prompts/judge_pcb.md` ranks manufacturability, then electrical layout (decoupling, crystal, USB,
power width, ground return), then craft (short direct tracks, few vias) — it says nothing about
trace angles, and it is where the one three-judge flip and both human-decided panel TIEs come from.
The schematic prompt's criteria (misleading connectivity, text overlap, flow and intent) are the
ones the human's schematic reasons use, and there the strong judges have 0 flips. Adding a
trace-geometry line to the PCB prompt is a pre-registration change (SR-2005 amendment 2) and would
re-judge nothing already recorded. **Done in SR-2145**: priority 3 of `prompts/judge_pcb.md` (and the
rejected absolute variant) now names 45°/curved bends over orthogonal jogs, connectors on the board
edge, and that a pour is not a merit in itself. Every ballot under `judging/` up to and including
the round-4 D1 re-judge and the SR-2131 re-judges was bought under the old wording; `judge_api.py`
records the prompt hash per run, so a run's `api_run.json` says which prompt it used. **Measured in
SR-2180** (`RESULTS_PROMPT2_2180.md`, $6.36): the judges act on the line (geometry words in 47 % of
round-4 PCB reasons vs 16 %), it changes 4 of 22 round-4 and 4 of 18 round-5 PCB verdicts, moves no
gate's state, keeps the controls at 0, and matches the engineer exactly as often as before.

**Limits.** One labeller, one pass, standard orientation only, 20 real pairs. The human's vote mix
is LEFT 8 / RIGHT 2 / TIE 10; the mirror pass that would measure the human's own position bias is
another 20–40 minutes of labelling, not done. Fable agreeing with the human most (12/20) and Opus
least of the three (8/20) is a difference in TIE appetite, not in direction — all three have the
same single flip — so the per-PR guard (Opus, both orders) and the round gate (D1) stand; a judge
LEFT/RIGHT where the human says TIE is the expected disagreement, and a judge on the opposite side
is the one to investigate.

## Spend

| design | what was bought | $ |
|---|---|---|
| D1 | MIR ×3 | 8.51 |
| D2 | STD run_c | 3.03 |
| D3 | Haiku both orders ×3 | 0.09 |
| D4 | Opus and Sonnet `low` + `medium`, Fable `low` | 2.57 |
| D4 | Opus and Sonnet `max`: 8 000-token pass (truncated 57 %), 24 000-token re-buy, and a 5-ballot re-buy cancelled in flight (1 answered, truncated again) | 22.65 |
| D5 | rubric ×2 | 6.92 |
| D6 | absolute ×2 (the first submission errored on a schema bound the API does not accept: $0) | 12.03 |
| D7 | context ×2 | 3.93 |
| controls | identical ×2 | 0.83 |
| guard | the live per-PR recipe on 5 sheets | 0.21 |
| **total** | | **60.77** (cap $60; the `max` re-buys are the overshoot, and the lesson: a truncated ballot is billed at the ceiling) |
