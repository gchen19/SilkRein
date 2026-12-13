# SR-3584 part A — a salience floor for schematic judge pairs

> **Amendment 2026-12-13 (SR-3598): the floor failed its first new test and is now OFF by default.**
> Ballot 3 put 39 single-defect pairs in front of the same human: all 39 scored 0.003–0.045, below
> 0.065, and the human saw the defect on 33 (judge agreed on 32, no opposite calls). SR-3432's invisible
> nudges sit in the same range (0.001–0.035), so `changed_frac` cannot separate them. The calibration
> below is kept as the record; the history re-tally that applies the floor is not a finding.
> Results: `experiments/human_anchor_sch3_3598/RESULTS.md` (PR SR-3615).

**Pre-registration (2026-12-11, before the floor is used on any new pair):**
`salience.FLOOR = 0.065` on `score = changed_frac` with `VIEW = 1400`, `INK = 160`, `TOL = 3`
(`harness/salience.py`). A schematic pair scoring below it is a TIE and is not sent to the judge
(`compose_pairs.py`, on by default). Changing the measure or the floor needs a new human anchor, not a
judge run and not a re-fit to these two ballots.

This is a **calibration on two human ballots, not a validated threshold.** Every number below comes
from the ballots the floor was fitted on, or from one older ballot that was looked at in the same
session. The first ballot taken after this PR is the first real test.

## The measure

For each pair, per side: grey, trim to the ink, scale to 1,400 px on the long edge (the whole-sheet
scale both the judge stimulus and the ballot page use). The right side is then registered onto the left
by a scale and translation search. `render_sheets.py` crops each sheet to its content and chooses a dpi
from it, so one label pushed past the old edge rescales and shifts the whole drawing; without
registration, 34 of the 36 SR-3281 pairs read as "everything changed". Ink is grey < 160. A pixel of ink
with no ink from the other side within 3 px is **changed ink**. `score` is changed ink divided by all
ink on both sides (`changed_frac`): the share of the drawing that changed. The code also reports the
largest connected changed region and the number of regions, but they do not gate.

It is deterministic and uses only numpy, PIL and scipy.ndimage/signal. It takes about 1 s for a pair
whose two crops are the same size and 3–10 s for one that needs the scale search.

## Calibration (`judging/salience_3584/calibrate.py` → `calibration.json`)

| set | pairs | human | score range | below 0.065 |
|---|---|---|---|---|
| SR-3432 label nudges (SR-2387 / SR-2310) | 36 | 36 TIE | 0.0012 – **0.0352** | 36 / 36 |
| SR-3281 crystal wiring (SR-3000 r2–r4) | 36 | 35 picked, 1 TIE | **0.1266** – 0.7159 (TIE pair 0.360) | 0 / 36 |
| identical controls (both ballots) | 8 | 8 TIE | 0 | 8 / 8 |

**Margins:** the floor is 1.85× the highest SR-3432 score and 1.95× below the lowest SR-3281 pick. It is
the geometric mean of those two scores, rounded. Any floor from 0.036 to 0.126 fits both ballots
equally well; the re-score below gives both ends of that range.

### Candidate measures (TOL 1–5 px, region merge 6–30 px)

| measure | SR-3432 max | SR-3281 min picked | ratio |
|---|---|---|---|
| raw changed pixels (\|diff\|>30, no registration) | 4,956 | (34 of 36 are "the whole sheet") | — |
| largest changed region, TOL 2, merge 6 | 1,602 px | 1,736 px | 1.08 |
| largest changed region, TOL 3–4, any merge | 1,263–1,776 | 956–1,490 | 0.67–0.99 (overlap) |
| changed ink, TOL 2–5 | 2,244–3,541 | 2,829–3,772 | 1.07–1.26 |
| **changed_frac, TOL 3** | **0.035** | **0.127** | **3.60** |
| changed_frac, TOL 5 | 0.025 | 0.108 | 4.35 |

The largest connected region, the measure the issue suggested, does not separate the two ballots. A
label nudged a few millimetres leaves a "ghost" region as large as a moved crystal block (SR-3432 p14
ferrite_bead_pi: the +3V3 text moved under its own outline, 1,602 px). What separates them is how
much of the drawing changed. TOL 3 was chosen over 4–5 because it is the smallest tolerance with a
wide margin. A larger one starts to absorb real moves of thin wires.

### The older anchors: where the floor is wrong

**SR-2301 drift anchor (20 pairs + 2 controls, small drift changes, human told to open each image at
full size and hunt for the difference):** 17 of the 20 score below the floor, and the human picked a
side on **6 of those 17** (d03 por_rc 0.036, d05 bus_with_third_consumer 0.020, d06 flasher_astable
0.035, d07 opamp_integrator 0.007, d15 t_filter 0.033, d17 ferrite_bead_pi 0.042). Their reasons are
label-overlap fixes ("VCC label is not overlapping"). So **the floor hides real human preferences** when
the reader is primed and zoomed in. Two pairs above the floor were picked (d18, d22) and one above it
was a TIE (d04).

**What the judge did on those same pairs is the argument for the floor anyway.** Below the floor,
pooling SR-3432 and the drift anchor (53 pairs), Opus in both orders picked a side on 34. The human
picked **the same side on 2** (d06, d07), called **TIE on 29**, and picked **the opposite side on 3**
(d03, d05, d15). On the six sub-floor pairs the human did decide, the judge was right on 2, wrong on 3
and TIE on 1. Above the floor (SR-3281 and the drift anchor, 39 pairs), the judge picked 31 and the human
agreed on 25, TIE on 1, opposite on 5.

So below the floor a judge verdict says nothing about a reader's preference: it matched one on 2 of 34
picks. Above it, the judge is right most of the time (25 of 31).

**SR-2139 round-4 anchor (7 schematic arm pairs + 1 control):** 0.607–1.0. The human picked 3 and called
TIE on 4, so every pair is above the floor. Arm-vs-arm pairs (different agents' designs) are never
near it.

## Default: ON in `compose_pairs.py` (`--no-salience-floor` to judge everything)

Why on by default:

1. Below the floor the judge's pick is not a reader's pick (2 of 34, above), so buying that ballot buys
   a verdict that the reading rules then treat as evidence. That is how SR-2403 and SR-2350 approved
   label-nudge PRs that a human could not tell apart (SR-3432).
2. It saves money and gives the same reading. A per-PR guard is mostly sub-floor pairs (pr_2310: 63 of
   63), and `TIE` is what the skill already says is the normal result for a subtle change.
3. It cannot hide a big change. Every arm, motif or crystal pair measured scores at least 0.127.
4. With no pair below the floor, the key, batches and shuffle are byte-identical to the
   pre-SR-3584 output for the same seed: the floor uses no randomness. So the round pipelines do not
   change.

What it costs: the drift anchor shows a primed reader *does* sometimes prefer a sub-floor fix. Use
`--no-salience-floor` when the question is "did anything at all change for the better" (a planted
single-label defect, a label-legibility study), and report that run as such. That is also the lane
part B of SR-3584 (the defect-kind ballot) will measure.

## Re-score of past judge records (`judging/salience_3584/rescore.py` → `rescore.json`, no API spend)

Each side was rebuilt from the emit golden at the judged commit with the harness renderer. Every one of
the 247 rebuilt pairs recomposes to exactly the `px_disk` that `api_run.json` recorded. The 36 SR-3000
pairs are the judge folders' own PNGs; 25 of them also match `px_disk`, and r4 has no `api_run.json`.

| record | head vs base | n | below 0.065 | judge before (W/T/L) | after (W/T/L) | changes the PR reading? |
|---|---|---|---|---|---|---|
| pr_2387/main (PR SR-2403) | head vs main | 11 | 11 | 6/5/0 | 0/11/0 | still ships; the "head better" evidence is gone |
| pr_2387/r6 | head vs r6 | 29 | 25 | 24/5/0 | 4/25/0 | still ships |
| pr_2310/main (PR SR-2350) | head vs main | 63 | 63 | 51/12/0 | 0/63/0 | still ships; all 51 wins were sub-floor |
| pr_2310/r6 | head vs r6 | 29 | 28 | 21/5/3 | 1/28/0 | still ships |
| drift m1 (SR-2301) | now vs m1 | 86 | 59 | 63/17/6 | 20/65/1 | still "now is better" |
| **drift r6 (SR-2301)** | now vs r6 | 29 | 29 | **5/11/13** | **0/29/0** | **yes: the "regression since round 6" disappears** |
| osc4_3000 r2 (SR-3000) | head vs base | 11 | 0 | 7/2/2 | 7/2/2 | no |
| osc4_3000 r3 | head vs base | 14 | 0 | 10/2/2 | 10/2/2 | no |
| osc4_3000 r4 | head vs base | 11 | 0 | 9/1/1 | 9/1/1 | no |

The reading rule is "base wins > head wins + 2 is a regression". Only one recorded verdict changes
state under it: the SR-2301 drift check's 13-loss finding against round 6, which became the SR-2310 fix
work. At the floor every one of its 29 pairs is sub-floor. At 0.035, the lowest floor the
calibration allows, it is 2/26/1, which is still no regression. The anchor agrees: of the four pairs in
it where Opus preferred the old drawing, the human said TIE on two ("barely any different visually"),
agreed on one, and picked the other side on one. Over the whole calibrated range (0.035 – 0.127),
pr_2387/main, pr_2310/main and drift r6 never show a head-vs-base gap above 2. The SR-3000 rounds do not
move.

**Not reconstructed:** pr_2509 r1/r2 (3 + 3), floor_2407 (4), density_2460 d0/b30 (4 + 4),
multisheet_2389 (18 + 5 + 13) and osc4_3000/r4_recheck. Those runs judged `build_project` arms, not
goldens. Rebuilding them needs the builds re-run at their commits, and that was out of scope. The
round 1–7 arm pairs were not re-scored. They are different agents' designs; the one sample measured
(the round-4 anchor) is 0.61–1.0, far above the floor.

## Files

- `harness/salience.py`: the measure and `FLOOR`; `salience.py A.png B.png` or `--pair PAIR.png`.
- `harness/compose_pairs.py`: `--salience-floor N` / `--no-salience-floor`. A below-floor pair is
  written to `below_salience/`, recorded in `key.json`, and appears in no batch.
- `harness/judge_report.py`: tallies such a pair as a TIE, says how many of the ties were not judged,
  and lists each with its score.
- `judging/salience_3584/`: `calibrate.py`, `calibration.json`, `rescore.py`, `rescore.json`.
- `kicad_mcp/tests/test_judge_salience_3584.py`.
