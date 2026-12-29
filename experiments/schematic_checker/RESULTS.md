# Is a vision model good enough to check simple schematics? (2026-12-22)

**Yes, as a reviewer that reports. Not as a gate that refuses.** Fable finds nearly all planted defects on simple sheets
and rarely invents one, but it sends back about a third of the clean sheets, and a second run does not always agree.

63 sheets, shown one at a time as images only, in random order: 39 with one planted drawing defect (from
`experiments/human_anchor_sch3_3598/pairs.json`), 8 with one planted circuit error, 16 clean. Three passes: Fable twice
in different batches, Opus once. A separate agent graded every claim against the drawing source and the netlist.

| | Fable, run 1 | Fable, run 2 | Opus |
|---|---|---|---|
| planted drawing defects found | 37 / 39 | 37 / 39 | 37 / 39 |
| planted circuit errors found | 7 / 8 | 8 / 8 | 8 / 8 |
| must-fix claims that were false | 3 / 64 | 2 / 63 | 1 / 50 |
| all claims that were false | 8 / 287 | 11 / 321 | 1 / 249 |
| clean sheets sent back | 5 / 16 | 7 / 16 | 5 / 16 |

The two Fable runs agree on the planted defect for 45 of 47 sheets and on the overall verdict for 56 of 63.

It also found real faults nobody planted: a reversed LED (confirmed in three specs by netlist), a gate bias of about
1.24 V on a 2N7002 whose threshold is 1 to 2.5 V (`common_source_amp`), and BOOT0 pulled high (`mcu_quad_decoupling`).
No other check in the repo reports any of these.

## How to use it

1. After the build's own checks pass, on sheets of about 15 parts or fewer.
2. Ask for located findings, not a score. Show them to the person; never refuse a build on them and never search
   against them (the repo's earlier finding on judges as objectives stands).
3. For an automatic action, take only must-fix findings that two runs both report.
4. Do not ask it about connectivity. The netlist comparison answers that exactly.

## Limits

- "Clean" means nothing was planted. Many of today's sheets have real flaws, so some of the clean sheets sent back
  may deserve it.
- The planted defects are single and mostly visible; subtle circuit errors are not covered.
- One agent did the grading and no person checked it. Per-claim grades: `graded.json`.
- Large sheets were not tested.
