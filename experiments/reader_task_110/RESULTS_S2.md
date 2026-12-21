# Reader-task test (#110 part C): session 2 and the crossover

Scored with `score_human.py` unchanged from `PREREGISTRATION.md`'s commit, on kit build `d75324500ba7`
(session 1: `6b7fada5a14e`). One reader, 5 circuits, AB/BA crossover.

## Deviation from the pre-registration: the washout

- **Pre-registered:** session 2 not before 2026-12-27, at least 7 days after session 1.
- **What happened:** session 2 was taken on the same day, about 4 hours after session 1 (the answer
  exports are 4 h 15 min apart).
- **What it can do to the result:**
  - Memory of a circuit carries into period 2. The relabelling (permuted reference numbers and local net
    names) keeps a remembered *answer* from being reused, but not a remembered *topology*.
  - Carry-over that is the same in both orders is the period effect, and the period correction takes it
    out. Here it is +2.7 s per question: period 2 was faster.
  - Carry-over that differs by order is not taken out. For example, reading the soup first could teach the
    circuit better (or worse) than reading the shipped sheet first. One reader and 5 circuits cannot
    measure that difference.
- **So the result below is reported as a deviation run, not as the pre-registered test.** A clean run
  needs either a fresh reader or a second crossover after a real washout.

## Result

| circuit | order | questions | raw Δ (soup − shipped) | corrected Δ |
|---|---|---:|---:|---:|
| crystal_load_caps | soup first | 8 | +3.4 s | +0.7 s |
| flasher_astable | soup first | 6 | +7.5 s | +4.8 s |
| ldo_3v3_board | shipped first | 8 | −0.1 s | +2.5 s |
| mcu_decoupling_congestion | shipped first | 8 | +4.4 s | +7.1 s |
| usb_front_end_c | soup first | 10 | +11.6 s | +8.9 s |

Δ is the difference of the per-circuit median seconds per question, over the questions both sessions
asked.

- **Period effect** (period 1 − period 2): +2.7 s. **Mean corrected soup − shipped:** +4.8 s per question.
- **Decision rule:** the soup is slower within circuit, after the period correction, on **5 of 5**
  circuits; the one-sided sign test gives p = 0.031. The floor clears the pre-set 4-of-5 threshold.
- **Without the correction** it is 4 of 5: ldo_3v3_board is −0.1 s raw. That circuit was shipped first, so
  the learning effect works against the soup there. The correction moves it, and the result leans on the
  correction for that one circuit.
- **crystal_load_caps** is +0.7 s corrected. That is inside any plausible noise for one reader; it
  counts toward the 5 only because the rule is a sign.

### Accuracy (secondary, decides nothing)

| session | shipped, lenient | soup, lenient |
|---|---|---|
| 1 | 17/20 | 22/24 (3 misread value questions left out) |
| 2 | 20/24 | 15/16 |

Accuracy is near ceiling in both conditions, as in session 1. It does not separate them.

### The pooled gap shrank

Session 1 pooled the medians at 13.8 s shipped against 24.3 s soup; session 2 at 15.8 s against 17.0 s.
Two things move together here: the circuits swapped conditions, and session 2 came 4 hours after session
1. The within-circuit table above is the comparison the design is built for; the pooled numbers are not.

## What this means

- **The stopwatch sees label soup, with one reader, at this size**, under the period correction. This is
  the calibration the soup was there for, and nothing more: label soup is a bad last resort, and beating
  it says nothing about a sheet being good.
- **It is weaker than session 1 suggested.** The mean corrected gap is +4.8 s per question, about a third
  of a question's time, and two circuits are within a few seconds of zero.
- **By the plan's rule, part C may go on to the next study** (shipped sheet against a datasheet-style
  reference drawing, `PREREGISTRATION.md` "The next study"). Two cautions for designing it:
  - Its effect will be smaller than soup against shipped. If soup gives +4.8 s, a real structural
    difference will need more questions per circuit or more circuits to show.
  - It needs the washout it pre-registers to be kept, or a design that does not depend on one
    (different circuits per condition, matched by family).
- **No tier, weight or golden changes** on this result (the plan's decision rule 4).

## Reproduce

```
kicad_mcp/.venv/bin/python experiments/reader_task_110/score_human.py --store <data store>/reader_task_110 --json <out>.json
```

Answers, keys and coded rows stay in the data store and are not committed.
