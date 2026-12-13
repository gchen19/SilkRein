# Held-out corpus validation scorecard

Regenerated **2026-08-23** on main `f6bdaf93` (SR-1099) by
`scripts/pcb_to_spec.py validate <board>/spec.json --entry single --render`
— the same generator, same entry mode and the same six committed
`spec.json` files (byte-identical since `404ce2f9`) as the 2026-07-16 card,
so the test set did not move underneath the measurement. Four boards ran
concurrently on a shared box (load 30-49 from other sessions), so the 07-16
walls are **not** a cost baseline — same code, same board, `interf_u` took
308 s in July and 1388 s today. The same-day `404ce2f9`-tree walls in the
last table are the honest cost comparison.

Measured at `f6bdaf93`; `git diff f6bdaf93..<PR base>` touches nothing under
`authoring/sch_gd/` or `authoring/sch/boundary_score.py`, so the emitter and the
scorer these numbers describe are the ones on `main`.

Full methodology, the three-frame control, and the ship/no-ship reasoning:
`design/sch_gd_1099_held_out_rebaseline_2026-08-23.md`.

## Verdict — generalization REGRESSED

* **Correctness: 3 of 6 boards no longer emit the spec's netlist.**
  `sonde_u` merges two nets (42 → 41 partitions: a decap node shorted to
  ground), `interf_u` and `kit` each split one (173 → 174, 278 → 279), and
  `interf_u` and `kit` each gained their first ERC error. All six were
  `netlist_ok: True` / ERC-0 in July. `verification/netlist.py` has not
  changed, so this is the emitter. → **SR-1125** (`priority:high`).
* **Legibility: mixed, and mostly better.** On the apples-to-apples A→B
  frame four boards improved (`bq25622_planes`, `esp_prog`, `interf_u`,
  `tigard` — `tigard` hard 26 → 10, `interf_u` better on all four tiers)
  and two regressed (`sonde_u` hard 7 → 10; `kit` lethal 29 → 55).
* **Everything else held**: all six still build, paper still resolves
  A4/A4/A4/A2/A1/A0, off-sheet is still 0 on every board.

Because of the correctness regression this card is **NOT** ratcheted —
see SR-1099 and the design note for why baselining now would enshrine it.

## Current state

| board | parts | nets | fidelity | paper | built | ERC err | netlist_ok | diag lex (L,H,S,C) | off-sheet | top defects | secs |
|---|---|---|---|---|---|---|---|---|---|---|---|
| bq25622_planes | 12 | 11 | placement-only | A4 | yes | 0 | True | [0, 3, 5, 7] | 0 | cosmetic:sub_threshold_graze x5; soft:critical_attach_far x3; hard:label_inside_body x2 | 14.7 |
| esp_prog | 18 | 24 | placement-only | A4 | yes | 0 | True | [0, 6, 0, 42] | 0 | cosmetic:structural_pin_label x34; cosmetic:sub_threshold_graze x7; hard:critical_attach_far x4 | 39.4 |
| sonde_u | 25 | 42 | full | A4 | yes | 0 | **False** | [10, 46, 13, 33] | 0 | cosmetic:sub_threshold_graze x24; hard:label_inside_body x21; hard:label_over_pin_text x13 | 79.9 |
| interf_u | 25 | 173 | full | A2 | yes | 1 | **False** | [5, 182, 29, 64] | 0 | hard:label_inside_body x96; hard:label_over_pin_text x79; cosmetic:sub_threshold_graze x56 | 1089.8 |
| tigard | 92 | 85 | placement-only | A1 | yes | 0 | True | [5, 123, 16, 194] | 0 | cosmetic:structural_pin_label x122; cosmetic:sub_threshold_graze x63; hard:label_inside_body x58 | 3505.0 |
| kit | 160 | 278 | full | A0 | yes | 1 | **False** | [63, 299, 272, 324] | 0 | cosmetic:sub_threshold_graze x276; hard:label_inside_body x150; soft:wire_over_pin_text x128 | 9409.8 |

## Delta vs 2026-07-16 (`404ce2f9`) — three frames

The lex tuple moved for TWO independent reasons, so a bare A→C diff is
not a generalization signal. SR-984 (`460b6d20`) re-tiered label defects
(it revoked the structural demotion for stacked labels), which shifts
mass from `cosmetic` up into `hard` on the SAME emit. To separate the
two, today's emitted `.kicad_sch` was re-scored with the `404ce2f9`
scorer:

- **A** = old scorer × old emit — the committed 07-16 card.
- **B** = old scorer × **new** emit — apples-to-apples: this is the
  **emitter / generalization delta**.
- **C** = new scorer × new emit — what the current card reports.

| board | A (07-16) | B (new emit, old scorer) | A→B emitter verdict | C (new emit, new scorer) | B→C scorer effect |
|---|---|---|---|---|---|
| bq25622_planes | [0, 0, 7, 12] | [0, 0, 6, 9] | **BETTER** | [0, 3, 5, 7] | WORSE |
| esp_prog | [0, 7, 2, 44] | [0, 6, 0, 42] | **BETTER** | [0, 6, 0, 42] | same |
| sonde_u | [9, 7, 26, 64] | [9, 10, 30, 56] | **WORSE** | [10, 46, 13, 33] | WORSE |
| interf_u | [4, 13, 117, 167] | [3, 7, 108, 162] | **BETTER** | [5, 182, 29, 64] | WORSE |
| tigard | [4, 26, 80, 255] | [3, 10, 73, 252] | **BETTER** | [5, 123, 16, 194] | WORSE |
| kit | [29, 94, 408, 465] | [55, 45, 391, 470] | **WORSE** | [63, 299, 272, 324] | WORSE |

### Build / ERC / netlist (scorer-independent)

`verification/netlist.py` is **byte-identical** to `404ce2f9`, so any
`netlist_ok` movement is purely the emitter.

| board | built 07-16 → now | ERC err 07-16 → now | netlist_ok 07-16 → now | partition spec/emit | secs 07-16 (contended) | secs SAME-DAY old-tree → new-tree |
|---|---|---|---|---|---|---|
| bq25622_planes | yes → yes | 0 → 0 | True → True | - | 5.8 | 17.9 → 14.7 (0.82x) |
| esp_prog | yes → yes | 0 → 0 | True → True | - | 10.1 | 30.1 → 39.4 (1.31x) |
| sonde_u | yes → yes | 0 → 0 | True → False | 42/41 | 16.8 | 58.3 → 79.9 (1.37x) |
| interf_u | yes → yes | 0 → 1 | True → False | 173/174 | 308.1 | 1388.5 → 1089.8 (0.78x) |
| tigard | yes → yes | 0 → 0 | True → True | - | 892.8 | n/a → 3505.0 |
| kit | yes → yes | 0 → 1 | True → False | 278/279 | 4779.4 | n/a → 9409.8 |

## 2026-07-16 card (`404ce2f9`) — retained for diffing

| board | paper | ERC err | netlist_ok | diag lex | secs |
|---|---|---|---|---|---|
| bq25622_planes | A4 | 0 | True | [0, 0, 7, 12] | 5.8 |
| esp_prog | A4 | 0 | True | [0, 7, 2, 44] | 10.1 |
| sonde_u | A4 | 0 | True | [9, 7, 26, 64] | 16.8 |
| interf_u | A2 | 0 | True | [4, 13, 117, 167] | 308.1 |
| tigard | A1 | 0 | True | [4, 26, 80, 255] | 892.8 |
| kit | A0 | 0 | True | [29, 94, 408, 465] | 4779.4 |

