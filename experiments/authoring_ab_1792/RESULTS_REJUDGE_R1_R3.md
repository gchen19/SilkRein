# SR-2131 — rounds 1–3 of SR-1792 re-judged under D1

Follow-up to SR-2108 (`RESULTS_JUDGE_DESIGNS.md`): the in-session judge design rounds 1–4 used agrees with
itself on 32 of 44 pairs with 11 flips, so its ballots could not be compared with round 4 (re-judged under
D1 in `judging/r4_api/run_a` + `d1_m`) or with round 5. This re-judges every round-1 to round-3 pair under D1 —
Opus, Sonnet and Fable, each seeing the pair and its mirror, effort `high`, one pair per request
(`harness/judge_api.py`), a judge's two orientations must agree or it is a TIE, the panel is >= 2 agree —
plus a pixel-identical control arm per batch. No arm was re-run. Analysis: `harness/analyze_rejudge.py`.
Ballots: `judging/{main,d2,r3,r3_supp}_api/{d1_std,d1_mir,ctrl_std,ctrl_mir}/`.

**Spend: $15.20** for 750 ballots (D1 $12.99, identical controls $2.21); cap $30. 0 failed, refused or
truncated ballots.

## Stimuli

The original pair images were composed in session scratchpads that no longer exist. Every arm project is
committed (`runs/`, `runs_r3/`), so all 30 were re-rendered with `harness/evaluate.py` unchanged and the
pairs re-composed. Validation: `compose_r3.py` run on the committed `judging/r3/arms.json` reproduces round
3's `key.json` bit for bit (same pair list, same seed, same sides). Rounds 1 and 2 reproduce the same pairs
with 3 and 1 sides swapped — the control jitter (SR-1810) was added to `compose.py` after round 1 and shifts the
RNG — and the supplementary round's shuffle does not reproduce at all. So every round was composed
**directly from its committed `key.json`** (circuit, modality, left, right, control), which is the record of
what the in-session judges saw; the pair images are in `~/silkroute-eval-data/r1_r3_pairs/`. The renders are
today's `evaluate.py` on the same KiCad files; pixel equality with the originals cannot be checked.

## Summary

| round | real pairs | panel agree | moved to / from TIE | flips | finals changed (veto kept) | D1 $ |
|---|---|---|---|---|---|---|
| 1 (`main`, SR-1798) | 18 | 18 | 0 | 0 | 0 | 2.39 |
| 2 (`d2`, SR-1798 supplementary) | 2 | 1 | 1 | 0 | 1 | 0.88 |
| 3 (`r3`, SR-1810) | 51 | 39 | 12 | 0 | 7 | 7.32 |
| 3 supplementary (`r3_supp`) | 18 | 15 | 2 | 1 | 3 | 2.40 |

Across 89 real pairs the in-session panel and the D1 panel disagree outright on **one** pair; 15 pairs move
between a verdict and a TIE, almost all of them in-session 2–1 or 3–0 calls that D1 reports as a close call.
The recorded headlines of all three rounds stand; what changes is which cells are known to be close.

## Round 1 (`main`): 18 of 18 identical

Every pair the in-session panel decided, D1 decides the same way, 17 of 18 unanimously in both orders; one
pair (afe4ch PCB, Br vs D) is D 2–1 under D1 against 3–0 recorded. Per judge: Opus 17/18, Sonnet 18/18, Fable
17/18 the same ballot as in session. The headline — the agent writing KiCad directly won every pre-registered
pair — is unchanged.

## Round 2 (`d2`): the one D2 win is a TIE

Round 1's only loss for the agent was the supplementary pair afe4ch PCB, A vs D2 (autorouter on the agent's
placement, pours equalised), recorded D2 3–0. Under D1 it is **TIE** (Opus TIE, Sonnet D2, Fable A). The
rp2040_min pair stays A 3–0. The round-1 sentence "the autorouter beat its hand routing on the analog board"
rests on a pair the new instrument calls even; round 3's daq_node D2 vs E (D2 3–0 recorded, D2/TIE/D2 under
D1) is the only D2 win that survives.

## Round 3 (`r3`): gate 0 of 14, unchanged; 12 pairs are closer than recorded

**Q1, the SR-1852 gate** (E ties or beats the same capable caller's A over 14 cells): **0 of 14 recorded, 0 of
14 under D1.** 10 of the 14 cells are A unanimous in both orders. The other four are decided by the fab-legal
veto under both instruments, and D1 shows the judges' own preference in them more plainly than the 2–1 calls
did:

| cell | recorded | D1 panel (opus/sonnet/fable) | final |
|---|---|---|---|
| afe4ch PCB, Sonnet | A_sonnet by veto; judges E 3–0 | E_sonnet (E/E/E) | A_sonnet (veto) |
| rp2040_min PCB, Opus | A_opus 2–1 | TIE (TIE/E_opus/TIE) | A_opus (veto) |
| rp2040_min PCB, Sonnet | A_sonnet by veto | TIE (TIE/TIE/A_sonnet) | A_sonnet (veto) |
| daq_node PCB, Fable | A by veto | TIE (TIE/E/TIE) | A (veto) |

So on the PCB side the judges' preference between E and A is even or for E in 4 of 7 capable-caller cells;
the gate stays at 0 because the E boards were not fab-legal (the recorded veto reasons, unchanged). On the
schematic side A is unanimous in all 7.

**E vs the automatic pipeline (B / C / D2), recorded E in 17 of 18:** under D1 three of E's wins become TIEs
(rp2040_min schematic C vs E: TIE/C/TIE; afe4ch PCB C vs E: C/TIE/TIE; afe4ch PCB D2 vs E: TIE/TIE/D2) and
the rest hold. daq_node D2 vs E stays D2.

**Finals changed, 7 of 51** (all listed by `analyze_rejudge.py`): six verdicts become TIE (the three above,
plus A_sonnet vs A on rp2040_min PCB, E vs E_opus on afe4ch schematic, A vs A_sonnet on afe4ch schematic where
all three judges TIE) and one TIE becomes a verdict (rp2040_min schematic E_opus vs E: E_opus, 2 of 3). The
other 13 vetoed pairs keep their veto.

Per judge against its own in-session ballot: Opus 35 same / 13 to-or-from TIE / 3 flips; Sonnet 34 / 11 / 6;
Fable 36 / 13 / 2. Position consistency under D1: Opus 44/57, Sonnet 43/57, Fable 44/57 — lower than round
4's (38–41 of 44); round 3's pairs include the 89-part daq_node boards, which are the hardest to read.

## Round 3 supplementary (`r3_supp`): 15 of 18, one flip

E beat the automatic one-shot B in 14 of 18 recorded; under D1 13 hold, afe4ch schematic B vs E_haiku goes
from E_haiku to TIE, and the two A_haiku vs B pairs on rp2040_min move: schematic **B → A_haiku**
(A_haiku/TIE/A_haiku, the one outright flip in the study) and PCB TIE → B (TIE/B/B). The recorded reading —
"Haiku alone fails, the automatic one-shot is Haiku's better default" — now has one schematic cell against it:
two judges in both orders preferred Haiku's own sparse schematic to the one-shot's. Haiku is not in any gate.

## Controls

| round | judge | jittered false prefs | identical false prefs |
|---|---|---|---|
| 1 | Opus / Sonnet / Fable | 1 / 4 / 1 of 8 ballots | 0 / 0 / 0 of 8 |
| 2 | Opus / Sonnet / Fable | 1 / 0 / 1 of 8 | 0 / 0 / 2 of 8 |
| 3 | Opus / Sonnet / Fable | 1 / 5 / 3 of 12 | 1 / 2 / 0 of 12 |
| 3 supp | Opus / Sonnet / Fable | 3 / 3 / 0 of 8 | 1 / 1 / 0 of 8 |

Panel false preferences: 0 on every jittered and every identical control, all four rounds (18 + 18 controls).
Sonnet's jittered false preferences (12 of 36 ballots) are the round-4 finding again: it is the judge that
notices the 2.5 % shrink. On identical controls every judge is at or below 2 of 12.

## What this settles

- **Rounds 1–4 are now on one instrument.** The cross-round comparison in `RESULTS_R4.md` (gate 1/14 vs round
  3's 0/14) holds under D1: round 4 re-judged is 1 of 14, round 3 re-judged is 0 of 14.
- **No recorded headline reverses.** The in-session panel was noisier than it looked (D1 moves 15 of 89 pairs
  to or from TIE) but its directional calls were right on 88 of 89 pairs.
- **The veto, not the judges, holds the round-3 PCB gate at 0.** Under D1 the judges prefer E or call it even
  in 4 of the 7 capable-caller PCB cells. Round 5's Q3 (fab-clean cells) is therefore the number to watch.
- **Round 2's autorouter claim is one TIE**, not a win; the 89-part D2 win (round 3) is the evidence that the
  router earns its place, and it stands.

## Deviations

- Pair images are re-renders, not the originals (above). The r3 key reproduces exactly from the committed
  composer; rounds 1, 2 and 3-supp were composed from the committed key.
- Identical controls per batch: 4 / 4 / 5 + 1 / 4 (round 3's second batch had one jittered control to copy),
  below the >= 4 the skill asks for in that one batch.
