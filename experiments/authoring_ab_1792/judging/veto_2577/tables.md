# SR-2577 — the extended fab veto over the recorded rounds (68 committed boards)

`veto_sweep.py report`, verbatim. Annotation only: no recorded verdict is changed.

## Boards with a nonzero legality column

`KiCad-confirmed` is KiCad's `courtyards_overlap` with the rule forced to `error` — what the veto counts. `check_placement` lists at most 40 overlaps; the listed ones are classed `bbox artefact` (both courtyards drawn, the exact test does not name the pair) or `not assessable` (a part has no drawn courtyard).

| board | DRC err / open (recorded) | fab violations | via size/drill | courtyard overlaps (bounding box) | KiCad-confirmed | listed: bbox artefact / not assessable | parts without a drawn courtyard | pad conflicts | KiCad DRC (placement kinds) |
|---|---|---|---|---|---|---|---|---|---|
| runs_r3/afe4ch/A_haiku | 0 / 0 | not measured: BoardUnreadable: afe4ch.kicad_pcb has 42 footprint(s) and 0 pad(s) — nothing to check | | | | | | | |
| runs_r3/afe4ch/E_haiku | 1573 / 47 | 0: – | – | 861 | 199 | 32 / 0 | 0 of 42 | 1290 | {'clearance': 499, 'courtyards_overlap': 199, 'hole_clearance': 14, 'pth_inside_courtyard': 94, 'shorting_items': 206} |
| runs_r3/afe4ch/E_sonnet | 5 / 0 | 0: – | 26 x 0.645/0.3 | 7 | 5 | 2 / 0 | 0 of 42 | 0 | {'courtyards_overlap': 5} |
| runs_r4/afe4ch/E_haiku | 16 / 2 | 0: – | 80 x 0.6/0.3 | 9 | 9 | 0 / 0 | 0 of 42 | 4 | {'clearance': 4, 'copper_edge_clearance': 1, 'courtyards_overlap': 9} |
| runs_r4/rp2040_min/E_haiku | 1691 / 93 | 0: – | – | 780 | 199 | 32 / 0 | 0 of 40 | 1163 | {'clearance': 500, 'courtyards_overlap': 199, 'hole_clearance': 102, 'npth_inside_courtyard': 10, 'pth_inside_courtyard': 197, 'shorting_items': 202} |
| runs_r4/rp2040_min/E_sonnet | 633 / 4 | 24: 24 x routed via drill 0.15 < 0.2 | 24 x 0.25/0.15, 121 x 0.5/0.3 | 4 | 4 | 0 / 0 | 0 of 40 | 3 | {'clearance': 3, 'courtyards_overlap': 4} |
| runs_r5/rp2040_min/E_opus | 0 / 2 | 0: – | 14 x 0.6/0.3, 73 x 0.645/0.3 | 1 | 0 | 1 / 0 | 0 of 40 | 0 | – |
| runs_r6/rp2040_min/E_sonnet | 1 / 43 | 0: – | 42 x 0.6/0.3 | 2 | 1 | 1 / 0 | 0 of 40 | 0 | {'courtyards_overlap': 1} |
| runs_r7/afe4ch/E_sonnet | 3 / 0 | 1: 1 x routed trace 0.1 < 0.127 | 26 x 0.6/0.3 | 0 | 0 | 0 / 0 | 0 of 42 | 0 | – |
| runs_r7/daq_node/E_sonnet | 795 / 3 | 16: 1 x routed trace 0.0889 < 0.127; 15 x routed via drill 0.15 < 0.2 | 3 x 0.25/0.15, 12 x 0.3/0.15, 130 x 0.5/0.3 | 7 | 7 | 0 / 0 | 0 of 89 | 1 | {'clearance': 2, 'courtyards_overlap': 7} |
| runs_r7/rp2040_min/E_opus | 0 / 0 | 0: – | 1 x 0.6/0.3, 64 x 0.645/0.3, 4 x 0.8/0.4 | 2 | 0 | 2 / 0 | 0 of 40 | 0 | – |

Every other board reads 0 / 0 / 0. Parts with no drawn courtyard, all boards: 5 of 3483 (runs_r3/rp2040_min/A_haiku: 1, runs_r4/daq_node/E_fable: 4); none of them is in a reported overlap (0 not assessable).

## Vias drilled under 0.30 mm (the floor SR-2546 measured against)

JLCPCB publishes 0.15 mm as the minimum via hole and prices a 0.2 mm hole as standard in a via of 0.45 mm or more. `now` is `validate_against_fab` on the corrected 0.20 mm floor.

| board | vias (size/drill) | DRC err / open (recorded) | fab violations at 0.30 | now |
|---|---|---|---|---|
| runs/rp2040_min/B | 6 x 0.545/0.2 | 8 / 24 | 6 | 0 |
| runs/rp2040_min/C | 6 x 0.545/0.2 | 7 / 8 | 6 | 0 |
| runs_r3/daq_node/A | 88 x 0.45/0.2 | 0 / 0 | 88 | 0 |
| runs_r3/daq_node/Br | 10 x 0.545/0.2 | 12 / 4 | 10 | 0 |
| runs_r3/daq_node/E | 4 x 0.545/0.2 | 4 / 82 | 4 | 0 |
| runs_r3/rp2040_min/A_opus | 4 x 0.45/0.2 | 0 / 0 | 4 | 0 |
| runs_r3/rp2040_min/E | 2 x 0.545/0.2 | 2 / 1 | 2 | 0 |
| runs_r3/rp2040_min/E_haiku_rebuilt | 8 x 0.545/0.2 | 11 / 38 | 8 | 0 |
| runs_r3/rp2040_min/E_opus | 3 x 0.545/0.2 | 4 / 6 | 3 | 0 |
| runs_r4/rp2040_min/E_sonnet | 24 x 0.25/0.15 | 633 / 4 | 24 | 24 |
| runs_r7/daq_node/E_sonnet | 3 x 0.25/0.15, 12 x 0.3/0.15 | 795 / 3 | 16 | 16 |

## Recorded PCB verdicts re-decided

160 recorded PCB pairs (r1: 12, r2 (D2): 2, r3: 28, r3 supp: 9, r4: 19, r5: 18, r6: 18, r7: 18, r5 re-judge (SR-2180): 18, r6/r7 re-judge (SR-2541): 18). 0 have a side with no committed board. The round-1-7 rule on the committed `eval_summary.json` reproduces the recorded veto and final on 160 of 160.


**The extended veto changes the veto on 0 recorded pairs and the final on 0.**


## The same, with the columns as SR-2546 first reported them

A 0.30 mm via-hole floor and the bounding-box courtyard count, unconfirmed: the reading SR-2577 was decided on. It would have changed the veto on **29** recorded pairs and the final on **12**. None of these survives: every one rests on a 0.2 mm via hole JLCPCB builds at the standard price, or on a courtyard overlap KiCad's exact test rejects.

| round | pair | caller | circuit | left | right | panel | recorded veto → final | extended veto → final | board: check |
|---|---|---|---|---|---|---|---|---|---|
| r3 | b1_pair_21 |  | daq_node | D2 | A | D2 | – → D2 | D2 → D2 | A (runs_r3/daq_node/A): fab.violations 88 |
| r3 | b2_pair_06 |  | daq_node | E | A | A | A → A | – → A | E (runs_r3/daq_node/E): fab.violations 4; A (runs_r3/daq_node/A): fab.violations 88 |
| r3 | b2_pair_07 |  | daq_node | A | Br | A | A → A | – → A | A (runs_r3/daq_node/A): fab.violations 88; Br (runs_r3/daq_node/Br): fab.violations 10 |
| r3 | b2_pair_20 |  | rp2040_min | E_opus | A_opus | A_opus | A_opus → A_opus | – → A_opus | E_opus (runs_r3/rp2040_min/E_opus): fab.violations 3; A_opus (runs_r3/rp2040_min/A_opus): fab.violations 4 |
| r3 | b2_pair_27 |  | rp2040_min | A | A_opus | A | – → A | A → A | A_opus (runs_r3/rp2040_min/A_opus): fab.violations 4 |
| r4 | b1_pair_11 |  | rp2040_min | E4_opus | A_opus | E4_opus | A_opus → A_opus | – → E4_opus (CHANGED) | A_opus (runs_r3/rp2040_min/A_opus): fab.violations 4 |
| r4 | b2_pair_08 |  | daq_node | E4_opus | A | E4_opus | A → A | – → E4_opus (CHANGED) | A (runs_r3/daq_node/A): fab.violations 88 |
| r4 | b2_pair_10 |  | daq_node | E4 | A | E4 | A → A | – → E4 (CHANGED) | A (runs_r3/daq_node/A): fab.violations 88 |
| r4 | b2_pair_22 |  | daq_node | E4_sonnet | A | E4_sonnet | A → A | – → E4_sonnet (CHANGED) | A (runs_r3/daq_node/A): fab.violations 88 |
| r5 | primary_pcb b1_pair_06 | sonnet | daq_node | E5 | A | A | A → A | – → A | A (runs_r3/daq_node/A): fab.violations 88 |
| r5 | primary_pcb b1_pair_11 | opus | daq_node | E5 | A | TIE | A → A | – → TIE (CHANGED) | A (runs_r3/daq_node/A): fab.violations 88 |
| r5 | primary_pcb b1_pair_12 | opus | rp2040_min | E5 | A | A | A → A | – → A | E5 (runs_r5/rp2040_min/E_opus): placement.courtyard_overlaps 1; A (runs_r3/rp2040_min/A_opus): fab.violations 4 |
| r5 | primary_pcb b1_pair_13 | fable | daq_node | E5 | A | E5 | – → E5 | E5 → E5 | A (runs_r3/daq_node/A): fab.violations 88 |
| r6 | primary_pcb b1_pair_01 | fable | daq_node | E6 | A | TIE | A → A | – → TIE (CHANGED) | A (runs_r3/daq_node/A): fab.violations 88 |
| r6 | primary_pcb b1_pair_08 | opus | rp2040_min | E6 | A | A | A → A | – → A | A (runs_r3/rp2040_min/A_opus): fab.violations 4 |
| r6 | primary_pcb b1_pair_09 | opus | daq_node | E6 | A | E6 | A → A | – → E6 (CHANGED) | A (runs_r3/daq_node/A): fab.violations 88 |
| r6 | primary_pcb b1_pair_13 | sonnet | daq_node | A | E6 | E6 | A → A | – → E6 (CHANGED) | A (runs_r3/daq_node/A): fab.violations 88 |
| r7 | primary_pcb b1_pair_02 | fable | daq_node | E7 | A | E7 | A → A | – → E7 (CHANGED) | A (runs_r3/daq_node/A): fab.violations 88 |
| r7 | primary_pcb b1_pair_05 | opus | daq_node | A | E7 | E7 | – → E7 | E7 → E7 | A (runs_r3/daq_node/A): fab.violations 88 |
| r7 | primary_pcb b1_pair_06 | sonnet | daq_node | E7 | A | A | A → A | – → A | E7 (runs_r7/daq_node/E_sonnet): fab.violations 16, placement.courtyard_overlaps 7, placement.pad_conflicts 1; A (runs_r3/daq_node/A): fab.violations 88 |
| r7 | secondary_pcb b1_pair_03 | opus | rp2040_min | E7 | E6 | E7 | E7 → E7 | – → E7 | E7 (runs_r7/rp2040_min/E_opus): placement.courtyard_overlaps 2 |
| r5 re-judge (SR-2180) | primary_pcb b1_pair_06 | sonnet | daq_node | E5 | A | A | A → A | – → A | A (runs_r3/daq_node/A): fab.violations 88 |
| r5 re-judge (SR-2180) | primary_pcb b1_pair_11 | opus | daq_node | E5 | A | E5 | A → A | – → E5 (CHANGED) | A (runs_r3/daq_node/A): fab.violations 88 |
| r5 re-judge (SR-2180) | primary_pcb b1_pair_12 | opus | rp2040_min | E5 | A | A | A → A | – → A | E5 (runs_r5/rp2040_min/E_opus): placement.courtyard_overlaps 1; A (runs_r3/rp2040_min/A_opus): fab.violations 4 |
| r5 re-judge (SR-2180) | primary_pcb b1_pair_13 | fable | daq_node | E5 | A | E5 | – → E5 | E5 → E5 | A (runs_r3/daq_node/A): fab.violations 88 |
| r6/r7 re-judge (SR-2541) | r7_primary_pcb b1_pair_02 | fable | daq_node | E7 | A | E7 | A → A | – → E7 (CHANGED) | A (runs_r3/daq_node/A): fab.violations 88 |
| r6/r7 re-judge (SR-2541) | r7_primary_pcb b1_pair_05 | opus | daq_node | A | E7 | E7 | – → E7 | E7 → E7 | A (runs_r3/daq_node/A): fab.violations 88 |
| r6/r7 re-judge (SR-2541) | r7_primary_pcb b1_pair_06 | sonnet | daq_node | E7 | A | E7 | A → A | – → E7 (CHANGED) | E7 (runs_r7/daq_node/E_sonnet): fab.violations 16, placement.courtyard_overlaps 7, placement.pad_conflicts 1; A (runs_r3/daq_node/A): fab.violations 88 |
| r6/r7 re-judge (SR-2541) | r7_secondary_pcb b1_pair_03 | opus | rp2040_min | E7 | E6 | E7 | E7 → E7 | – → E7 | E7 (runs_r7/rp2040_min/E_opus): placement.courtyard_overlaps 2 |
